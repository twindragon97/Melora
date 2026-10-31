/// Interruptor «Use my history for recommendations», guardado en el servidor
/// (M23a C2, `m23a-signals.md` §8 y A3/A4).
///
/// Vive en el servidor para que sobreviva a reinstalar y vaya entre aparatos.
/// El valor local anterior (`Preference.useHistoryForRecommendations`, sólo en
/// memoria) se ignora: no había nada persistido que migrar.
///
/// Riverpod 3 conserva la instancia del notifier al reconstruirse tras un
/// cambio de usuario, así que **tras cada `await`** se comprueba usuario y
/// generación ([_isCurrent]) y `build()` sube la generación.
///
/// La pulsación es optimista (ui-feedback R1-R3). Hay un PUT en vuelo y, como
/// mucho, un valor pendiente (el último pulsado), así que dos escrituras nunca
/// se cruzan. Un rechazo **4xx** significa «no se guardó» y se vuelve al último
/// valor confirmado. Un fallo **sin respuesta útil** (red, plazo, 5xx) no dice
/// nada: el PUT pudo aplicarse con la respuesta perdida, así que
/// se relee el servidor para conciliar y, mientras no se sepa, lo confirmado
/// no es fiable ([_isConfirmedDoubtful]) y no se omite ningún envío.
library;

import 'dart:async';

import 'package:flutter/foundation.dart' show debugPrint;
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/personalization_settings_repository.dart';
import '../ui/strings/app_strings.dart';
import 'session_controller.dart';
import 'toast_controller.dart';

class PersonalizationSettingsState {
  const PersonalizationSettingsState({
    this.useListeningHistory,
    this.hasWriteFailed = false,
    this.isWriteOutcomeUnknown = false,
    this.hasReadFailed = false,
  });

  /// `null` hasta que el servidor responde: no se afirma nada (ui-feedback R7).
  final bool? useListeningHistory;

  /// La lectura falló y no hay ningún valor confirmado en esta sesión. Con
  /// valor confirmado, una relectura fallida se ignora sin alarma.
  final bool hasReadFailed;

  /// Marca persistente (R4): la última escritura falló. Se apaga con la
  /// siguiente pulsación; una relectura no la borra.
  final bool hasWriteFailed;

  /// Con [hasWriteFailed]: no hubo respuesta ni se pudo conciliar, así que no
  /// se sabe si el servidor guardó el valor. El texto no puede decir que se
  /// deshizo.
  final bool isWriteOutcomeUnknown;
}

class PersonalizationSettingsController
    extends Notifier<PersonalizationSettingsState> {
  int _generation = 0;

  bool _isReading = false;
  bool _isWriting = false;

  /// Último valor pulsado que aún no ha salido; `null` si no hay ninguno.
  bool? _pendingValue;
  int _writeFlights = 0;

  /// Último valor que el servidor dijo; a él se vuelve si una escritura falla.
  /// `null` mientras no haya dicho ninguno: nunca se inventa.
  bool? _confirmed;

  /// Un PUT acabó sin respuesta: el servidor pudo guardarlo. Hasta que una
  /// respuesta o una lectura lo aclare, `_confirmed` puede ser mentira.
  bool _isConfirmedDoubtful = false;

  /// Valor del PUT cuya suerte se ignora (`isWriteOutcomeUnknown`); permite
  /// decidir, cuando una lectura aclara la duda, si hubo fallo o no.
  bool? _unknownAttempt;

  @override
  PersonalizationSettingsState build() {
    _generation++;
    _isReading = false;
    _isWriting = false;
    _pendingValue = null;
    _writeFlights = 0;
    _confirmed = null;
    _isConfirmedDoubtful = false;
    _unknownAttempt = null;
    final String? userId = ref.watch(
      sessionControllerProvider.select((SessionState s) => s.user?.id),
    );
    if (userId != null) {
      // Fuera de `build`: asignar `state` aquí dentro no está permitido.
      scheduleMicrotask(() => unawaited(refresh()));
    }
    return const PersonalizationSettingsState();
  }

  String? get _userId => ref.read(sessionControllerProvider).user?.id;

  String? get _baseUrl => ref.read(sessionControllerProvider).server?.url;

  PersonalizationSettingsRepository get _repository =>
      ref.read(personalizationSettingsRepositoryProvider);

  bool _isCurrent(int generation, String? userId) =>
      ref.mounted && generation == _generation && userId == _userId;

  /// El repositorio no lanza, pero una excepción imprevista no puede dejar un
  /// indicador de «en curso» encendido: se cuenta como respuesta inválida.
  Future<PersonalizationSettingsResult> _guarded(
    Future<PersonalizationSettingsResult> Function() call,
  ) async {
    try {
      return await call();
    } on Exception catch (exception) {
      // Un `Error` (fallo de programación) no se disfraza: sube, y los
      // `finally` de quien llama dejan las banderas en su sitio.
      debugPrint('PersonalizationSettingsController: ${exception.runtimeType}');
      return const PersonalizationSettingsFailure(
        PersonalizationSettingsErrorCode.invalidResponse,
      );
    }
  }

  /// Lee el valor del servidor. Si ya hay uno confirmado y la lectura falla,
  /// lo conserva sin avisar; si no lo hay, marca el fallo para ofrecer
  /// reintento. Con una lectura en curso no lanza otra.
  Future<void> refresh() async {
    final String? baseUrl = _baseUrl;
    final String? userId = _userId;
    if (baseUrl == null || userId == null || _isReading) {
      return;
    }
    final int generation = _generation;
    final int flightsAtLaunch = _writeFlights;
    final bool wasWritingAtLaunch = _isWriting;
    _isReading = true;
    if (state.hasReadFailed) {
      state = PersonalizationSettingsState(
        useListeningHistory: state.useListeningHistory,
        hasWriteFailed: state.hasWriteFailed,
        isWriteOutcomeUnknown: state.isWriteOutcomeUnknown,
      );
    }
    try {
      final PersonalizationSettingsResult result = await _guarded(
        () => _repository.read(baseUrl: baseUrl),
      );
      if (!_isCurrent(generation, userId)) {
        return;
      }
      // Una lectura cruzada con una escritura puede traer el valor de antes de
      // ella: no es más nueva que lo confirmado, se descarta entera.
      if (wasWritingAtLaunch || flightsAtLaunch != _writeFlights) {
        return;
      }
      if (result is! PersonalizationSettingsSuccess) {
        if (_confirmed == null) {
          state = const PersonalizationSettingsState(hasReadFailed: true);
        }
        return;
      }
      _confirmed = result.useListeningHistory;
      _isConfirmedDoubtful = false;
      // La marca de fallo sobrevive a la relectura (R4): el usuario puede no
      // haber visto el aviso. Se apaga con la siguiente pulsación. Salvo la
      // duda: esta lectura la resuelve. Si el servidor tiene lo intentado no
      // hubo fallo; si no, queda la marca con el texto de «deshecho».
      final bool wasUnknown = state.isWriteOutcomeUnknown;
      final bool hadWriteApplied =
          wasUnknown && result.useListeningHistory == _unknownAttempt;
      if (wasUnknown) {
        _unknownAttempt = null;
      }
      state = PersonalizationSettingsState(
        useListeningHistory: result.useListeningHistory,
        hasWriteFailed: state.hasWriteFailed && !hadWriteApplied,
      );
    } finally {
      // Sin esto, una sesión nueva ya reinició `_isReading` y no se pisa.
      if (generation == _generation) {
        _isReading = false;
      }
    }
  }

  /// Pone el valor al instante y lo guarda; si falla, lo deshace con aviso.
  Future<void> set({required bool useListeningHistory}) async {
    final String? baseUrl = _baseUrl;
    final String? userId = _userId;
    // Sin valor confirmado el control no se puede pulsar; esto lo asegura.
    if (baseUrl == null || userId == null || _confirmed == null) {
      return;
    }
    state = PersonalizationSettingsState(
      useListeningHistory: useListeningHistory,
    );
    _pendingValue = useListeningHistory;
    if (_isWriting) {
      return;
    }
    await _flushPending(baseUrl: baseUrl, userId: userId);
  }

  Future<void> _flushPending({
    required String baseUrl,
    required String userId,
  }) async {
    final int generation = _generation;
    _isWriting = true;
    try {
      while (_pendingValue != null) {
        final bool value = _pendingValue!;
        _pendingValue = null;
        if (value == _confirmed && !_isConfirmedDoubtful) {
          continue;
        }
        // Cuenta el comienzo y el final de cada vuelo: una lectura que se
        // cruzó con él pudo salir antes de que el servidor guardara el valor.
        _writeFlights++;
        final PersonalizationSettingsResult result = await _guarded(
          () => _repository.write(baseUrl: baseUrl, useListeningHistory: value),
        );
        if (!_isCurrent(generation, userId)) {
          return;
        }
        _writeFlights++;
        if (result is PersonalizationSettingsSuccess) {
          _confirmed = result.useListeningHistory;
          _isConfirmedDoubtful = false;
          if (_pendingValue == null) {
            state = PersonalizationSettingsState(
              useListeningHistory: result.useListeningHistory,
            );
          }
          continue;
        }
        final bool hasNoResponse =
            result is! PersonalizationSettingsFailure ||
            result.code != PersonalizationSettingsErrorCode.rejected;
        if (hasNoResponse) {
          _isConfirmedDoubtful = true;
        }
        // Con otra pulsación pendiente, ésa ya sustituye a ésta y saldrá aunque
        // coincida con lo confirmado (sigue en duda si no hubo respuesta).
        if (_pendingValue != null) {
          continue;
        }
        if (_isConfirmedDoubtful) {
          await _reconcile(
            baseUrl: baseUrl,
            userId: userId,
            generation: generation,
            attemptedValue: value,
          );
          if (!_isCurrent(generation, userId)) {
            return;
          }
        } else {
          _putBack(_confirmed);
        }
      }
    } finally {
      // `build()` ya reinició `_isWriting` para la nueva sesión: no se pisa.
      if (generation == _generation) {
        _isWriting = false;
      }
    }
  }

  /// Tras un fallo sin respuesta, el servidor decide el valor. Si ya guardaba
  /// el intentado, no hubo fallo; si no, se deshace de verdad. Si tampoco se
  /// le puede leer, se queda el último confirmado con la marca y un aviso que
  /// no afirma que se deshizo.
  Future<void> _reconcile({
    required String baseUrl,
    required String userId,
    required int generation,
    required bool attemptedValue,
  }) async {
    _writeFlights++;
    final PersonalizationSettingsResult result = await _guarded(
      () => _repository.read(baseUrl: baseUrl),
    );
    if (!_isCurrent(generation, userId)) {
      return;
    }
    _writeFlights++;
    final bool wasSuperseded = _pendingValue != null;
    if (result is PersonalizationSettingsSuccess) {
      _confirmed = result.useListeningHistory;
      _isConfirmedDoubtful = false;
      if (wasSuperseded) {
        // La pulsación más nueva ya está pintada y saldrá en la vuelta.
        return;
      }
      if (result.useListeningHistory == attemptedValue) {
        state = PersonalizationSettingsState(
          useListeningHistory: attemptedValue,
        );
        return;
      }
      _putBack(result.useListeningHistory);
      return;
    }
    if (wasSuperseded) {
      return;
    }
    _unknownAttempt = attemptedValue;
    state = PersonalizationSettingsState(
      useListeningHistory: _confirmed,
      hasWriteFailed: true,
      isWriteOutcomeUnknown: true,
    );
    ref
        .read(toastControllerProvider.notifier)
        .show(AppStrings.privacyUseHistoryOutcomeUnknown);
  }

  void _putBack(bool? value) {
    state = PersonalizationSettingsState(
      useListeningHistory: value,
      hasWriteFailed: true,
    );
    ref
        .read(toastControllerProvider.notifier)
        .show(AppStrings.privacyUseHistorySaveFailed);
  }
}

final NotifierProvider<
  PersonalizationSettingsController,
  PersonalizationSettingsState
>
personalizationSettingsControllerProvider =
    NotifierProvider<
      PersonalizationSettingsController,
      PersonalizationSettingsState
    >(PersonalizationSettingsController.new);
