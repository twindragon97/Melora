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
/// La pulsación es optimista (ui-feedback R1-R3). Gana la última: la respuesta
/// de una escritura vieja no toca el estado, salvo para recordar el último
/// valor que el servidor confirmó, que es al que se vuelve si la última falla.
library;

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/personalization_settings_repository.dart';
import '../ui/strings/app_strings.dart';
import 'session_controller.dart';
import 'toast_controller.dart';

class PersonalizationSettingsState {
  const PersonalizationSettingsState({
    this.useListeningHistory,
    this.hasWriteFailed = false,
    this.hasReadFailed = false,
  });

  /// `null` hasta que el servidor responde: no se afirma nada (ui-feedback R7).
  final bool? useListeningHistory;

  /// La lectura falló y no hay ningún valor confirmado en esta sesión. Con
  /// valor confirmado, una relectura fallida se ignora sin alarma.
  final bool hasReadFailed;

  /// Marca persistente (R4): la última escritura falló y se deshizo. Se apaga
  /// con la siguiente pulsación.
  final bool hasWriteFailed;
}

class PersonalizationSettingsController
    extends Notifier<PersonalizationSettingsState> {
  int _generation = 0;
  int _writeSequence = 0;
  int _readSequence = 0;

  bool _isReading = false;

  /// Último valor que el servidor dijo; a él se vuelve si una escritura falla.
  /// `null` mientras no haya dicho ninguno: nunca se inventa.
  bool? _confirmed;

  @override
  PersonalizationSettingsState build() {
    _generation++;
    _writeSequence = 0;
    _readSequence = 0;
    _isReading = false;
    _confirmed = null;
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
    final int writeAtLaunch = _writeSequence;
    final int read = ++_readSequence;
    _isReading = true;
    if (state.hasReadFailed) {
      state = PersonalizationSettingsState(
        useListeningHistory: state.useListeningHistory,
        hasWriteFailed: state.hasWriteFailed,
      );
    }
    final PersonalizationSettingsResult result = await _repository.read(
      baseUrl: baseUrl,
    );
    if (!_isCurrent(generation, userId) || read != _readSequence) {
      return;
    }
    _isReading = false;
    if (result is! PersonalizationSettingsSuccess) {
      if (_confirmed == null) {
        state = const PersonalizationSettingsState(hasReadFailed: true);
      }
      return;
    }
    _confirmed = result.useListeningHistory;
    // Una pulsación posterior a esta lectura es más nueva que ella.
    if (writeAtLaunch != _writeSequence) {
      return;
    }
    state = PersonalizationSettingsState(
      useListeningHistory: result.useListeningHistory,
    );
  }

  /// Pone el valor al instante y lo guarda; si falla, lo deshace con aviso.
  Future<void> set({required bool useListeningHistory}) async {
    final String? baseUrl = _baseUrl;
    final String? userId = _userId;
    // Sin valor confirmado el control no se puede pulsar; esto lo asegura.
    if (baseUrl == null || userId == null || _confirmed == null) {
      return;
    }
    final int generation = _generation;
    final int write = ++_writeSequence;
    state = PersonalizationSettingsState(
      useListeningHistory: useListeningHistory,
    );
    final PersonalizationSettingsResult result = await _repository.write(
      baseUrl: baseUrl,
      useListeningHistory: useListeningHistory,
    );
    if (!_isCurrent(generation, userId)) {
      return;
    }
    if (result is PersonalizationSettingsSuccess) {
      _confirmed = result.useListeningHistory;
      if (write == _writeSequence) {
        state = PersonalizationSettingsState(
          useListeningHistory: result.useListeningHistory,
        );
      }
      return;
    }
    if (write != _writeSequence) {
      return;
    }
    state = PersonalizationSettingsState(
      useListeningHistory: _confirmed,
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
