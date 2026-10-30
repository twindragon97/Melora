/// Controlador de la integración con Last.fm: estado del vínculo, leído del
/// servidor (M21 C2, `m21-lastfm-link.md` §1 y §4), y disponibilidad de
/// señales de personalización.
///
/// El estado es siempre lo que dijo el servidor. Las acciones (`link`,
/// `confirm`, `cancelPending`, `unlink`) devuelven un [LastFmActionResult] para
/// que la tarjeta muestre el aviso que toque; el estado ocupado de los botones
/// es de la tarjeta.
///
/// Riverpod 3 conserva la instancia del notifier al reconstruirse tras un
/// cambio de usuario, así que **tras cada `await`** se comprueba usuario y
/// generación ([_isCurrent]) y `build()` sube la generación. Mismo patrón que
/// `import_controller.dart`.
///
/// `D-15`: cuando cambia el estado del vínculo se invalidan los providers
/// derivados ([_invalidateDerivedProviders]).
library;

import 'dart:async';

import 'package:flutter/foundation.dart' show visibleForTesting;
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/lastfm_repository.dart';
import '../data/system_browser.dart';
import '../domain/lastfm.dart';
import '../domain/mix.dart';
import '../mock/mock_mixes.dart' as mock_mixes;
import 'lastfm_recent_controller.dart';
import 'session_controller.dart';

/// Qué pasó con una acción, para que la tarjeta lo cuente.
enum LastFmActionOutcome {
  /// Hecho. Con `confirm`, el estado puede ser `linked` o un fallo terminal:
  /// la tarjeta lo lee del estado.
  done,

  /// «I've authorized» y Last.fm aún no lo ha autorizado (estado `pending`).
  notAuthorizedYet,

  /// El servidor dio una URL que no es de Last.fm: no se abrió.
  urlRejected,

  /// La URL es válida pero el sistema no pudo abrirla: ofrecer «Copy link».
  notOpened,

  /// El servidor rechazó la acción o no contestó: ver `errorCode`.
  failed,

  /// La sesión cambió o se empezó otra acción: la respuesta no es de ahora.
  discarded,
}

class LastFmActionResult {
  const LastFmActionResult(
    this.outcome, {
    this.errorCode,
    this.failedUrl,
    this.queuedCount,
  });

  final LastFmActionOutcome outcome;

  /// Sólo con `retryScrobbles` correcto: cuántos scrobbles sin confirmar había
  /// al pedir el reintento, para anunciarlo.
  final int? queuedCount;

  /// Sólo con [LastFmActionOutcome.failed].
  final LastFmErrorCode? errorCode;

  /// Sólo con [LastFmActionOutcome.notOpened]: la URL que se intentó abrir, para
  /// que «Copy link» copie esa y no otra.
  final String? failedUrl;
}

const LastFmActionResult _discarded = LastFmActionResult(
  LastFmActionOutcome.discarded,
);

const LastFmActionResult _noConnection = LastFmActionResult(
  LastFmActionOutcome.failed,
  errorCode: LastFmErrorCode.network,
);

/// `true` mientras corre la confirmación silenciosa de la vuelta a primer plano
/// (D-290). Comparte cerrojo con las acciones del botón, así que la tarjeta se
/// ve ocupada igual que con una de ellas en vez de tragarse la pulsación.
final NotifierProvider<LastFmSilentCheck, bool> lastFmSilentCheckProvider =
    NotifierProvider<LastFmSilentCheck, bool>(LastFmSilentCheck.new);

class LastFmSilentCheck extends Notifier<bool> {
  @override
  bool build() {
    // Al cambiar de usuario la confirmación en vuelo queda descartada.
    ref.watch(sessionControllerProvider.select((SessionState s) => s.user?.id));
    return false;
  }

  void set({required bool isRunning}) => state = isRunning;
}

/// `true` si la última relectura de §2.1 falló con un estado ya cargado (M22
/// §9.7). El estado mostrado se conserva; esto sólo permite a la tarjeta decir
/// que puede estar viejo. Una lectura correcta lo apaga, aunque no traiga
/// `scrobbling` (servidor antiguo, §2.7).
final NotifierProvider<LastFmReadFailed, bool> lastFmReadFailedProvider =
    NotifierProvider<LastFmReadFailed, bool>(LastFmReadFailed.new);

class LastFmReadFailed extends Notifier<bool> {
  @override
  bool build() {
    // Un fallo de la sesión anterior no se queda para la siguiente.
    ref.watch(sessionControllerProvider.select((SessionState s) => s.user?.id));
    return false;
  }

  void set({required bool hasFailed}) => state = hasFailed;
}

class LastFmController extends Notifier<LastFmStatus> {
  int _generation = 0;
  bool _isActionRunning = false;

  /// Numera las lecturas de §2.1 (como `LastFmRecentController.load`): sólo la
  /// última lanzada, y ninguna anterior a un estado aplicado, puede escribir.
  /// Aparte de `_generation`, que las acciones suben al empezar: una lectura
  /// lanzada *durante* una acción comparte su generación y respondería con el
  /// recuento viejo después de que la acción confirmara el nuevo.
  int _readSequence = 0;
  int _lastLaunchedRead = 0;
  Future<bool>? _lastLaunchedReading;

  @override
  LastFmStatus build() {
    // Lo que seguía en vuelo de la sesión anterior queda descartado.
    _generation++;
    _isActionRunning = false;
    // Se reconstruye al cambiar de usuario: un estado leído para uno no puede
    // quedarse para el siguiente, ni siquiera en la ventana en que se limpia la
    // sesión.
    final String? userId = ref.watch(
      sessionControllerProvider.select((SessionState s) => s.user?.id),
    );
    if (userId != null) {
      // Fuera de `build`: asignar `state` aquí dentro no está permitido.
      scheduleMicrotask(() => unawaited(refresh()));
    }
    return const LastFmStatus(
      linkState: LastFmLinkState.unknown,
      readiness: PersonalizationReadiness.insufficient,
    );
  }

  String? get _userId => ref.read(sessionControllerProvider).user?.id;

  String? get _baseUrl => ref.read(sessionControllerProvider).server?.url;

  LastFmRepository get _repository => ref.read(lastFmRepositoryProvider);

  /// `userId` es el de la sesión al lanzar la llamada: si cambió mientras
  /// esperaba, la respuesta es de otro usuario.
  bool _isCurrent(int generation, String? userId) =>
      ref.mounted && generation == _generation && userId == _userId;

  /// Relee el estado del servidor (§1.1). Si falla y ya había un estado
  /// conocido, lo conserva: un fallo de red no convierte «vinculado» en
  /// «desconocido».
  ///
  /// Devuelve `true` si esta lectura, o la posterior a la que espera, trajo un
  /// estado nuevo. Con `false` lo que se ve puede ser viejo (fallo, descarte o
  /// sin sesión), aunque también sale si otra lectura posterior ya aplicó el suyo.
  Future<bool> refresh() async {
    final int generation = _generation;
    final String? userId = _userId;
    final String? baseUrl = _baseUrl;
    if (userId == null || baseUrl == null) {
      return false;
    }
    final int read = ++_readSequence;
    final Future<bool> reading = _readStatus(
      read: read,
      generation: generation,
      userId: userId,
      baseUrl: baseUrl,
    );
    _lastLaunchedRead = read;
    _lastLaunchedReading = reading;
    return reading;
  }

  Future<bool> _readStatus({
    required int read,
    required int generation,
    required String userId,
    required String baseUrl,
  }) async {
    final LastFmResult<LastFmStatus> result = await _repository.status(
      baseUrl: baseUrl,
    );
    if (!_isCurrent(generation, userId)) {
      return false;
    }
    if (read != _readSequence) {
      // Superada por otra lectura (nada la invalidó después): quien espera ésta
      // espera el estado aplicado, así que se le devuelve la última. Superada
      // por una acción, `_apply` ya dejó el estado y vale `false`.
      final Future<bool>? latest = _lastLaunchedReading;
      if (read < _lastLaunchedRead &&
          _readSequence == _lastLaunchedRead &&
          latest != null) {
        return latest;
      }
      return false;
    }
    final LastFmReadFailed failure = ref.read(
      lastFmReadFailedProvider.notifier,
    );
    if (result case LastFmSuccess<LastFmStatus>(:final value)) {
      failure.set(hasFailed: false);
      _apply(value);
      return true;
    }
    // Sin estado previo la tarjeta ya ofrece «Try again» por sí sola.
    failure.set(hasFailed: state.linkState != LastFmLinkState.unknown);
    return false;
  }

  /// «Connect» y «Reconnect» (§1.2, DM-9: desde `authError` no se desvincula
  /// antes). Pide el vínculo y abre la autorización en el navegador.
  Future<LastFmActionResult> link() async {
    final int? generation = _beginAction();
    if (generation == null) {
      return _discarded;
    }
    try {
      final String? userId = _userId;
      final String? baseUrl = _baseUrl;
      if (baseUrl == null) {
        return _noConnection;
      }
      final LastFmResult<LastFmStatus> result = await _repository.startLink(
        baseUrl: baseUrl,
      );
      if (!_isCurrent(generation, userId)) {
        return _discarded;
      }
      switch (result) {
        case LastFmFailure<LastFmStatus>(:final code):
          return _failed(code);
        case LastFmSuccess<LastFmStatus>(:final value):
          _apply(value);
          final LastFmPending? pending = value.pending;
          if (pending == null) {
            return _failed(LastFmErrorCode.invalidResponse);
          }
          return await _open(pending.authorizeUrl, generation, userId);
      }
    } finally {
      _endAction(generation);
    }
  }

  /// «Open again»: reabre la misma `authorizeUrl` del pendiente.
  Future<LastFmActionResult> openAuthorization() async {
    final LastFmPending? pending = state.pending;
    if (pending == null) {
      return _discarded;
    }
    return _open(pending.authorizeUrl, _generation, _userId);
  }

  /// Abre otro enlace de Last.fm (`manageAppsUrl`, «Powered by Last.fm»).
  Future<LastFmActionResult> openUrl(String url) =>
      _open(url, _generation, _userId);

  Future<LastFmActionResult> _open(
    String url,
    int generation,
    String? userId,
  ) async {
    if (!isLastFmUrl(url)) {
      return const LastFmActionResult(LastFmActionOutcome.urlRejected);
    }
    final bool isOpened = await ref.read(systemBrowserLauncherProvider)(
      Uri.parse(url),
    );
    if (!_isCurrent(generation, userId)) {
      return _discarded;
    }
    if (isOpened) {
      return const LastFmActionResult(LastFmActionOutcome.done);
    }
    return LastFmActionResult(LastFmActionOutcome.notOpened, failedUrl: url);
  }

  /// «I've authorized» (§1.3). [isSilent] es la confirmación de la vuelta a
  /// primer plano: mientras corre, [lastFmSilentCheckProvider] está activo.
  Future<LastFmActionResult> confirm({bool isSilent = false}) async {
    final int? generation = _beginAction();
    if (generation == null) {
      return _discarded;
    }
    if (isSilent) {
      ref.read(lastFmSilentCheckProvider.notifier).set(isRunning: true);
    }
    try {
      final String? userId = _userId;
      final String? baseUrl = _baseUrl;
      if (baseUrl == null) {
        return _noConnection;
      }
      final LastFmResult<LastFmStatus> result = await _repository.confirmLink(
        baseUrl: baseUrl,
      );
      if (!_isCurrent(generation, userId)) {
        return _discarded;
      }
      switch (result) {
        case LastFmFailure<LastFmStatus>(:final code):
          if (code == LastFmErrorCode.noPending) {
            // El pendiente caducó o lo cerró otro proceso: el estado de la
            // tarjeta está viejo.
            unawaited(refresh());
          }
          return _failed(code);
        case LastFmSuccess<LastFmStatus>(:final value):
          _apply(value);
          return LastFmActionResult(
            value.linkState == LastFmLinkState.pending
                ? LastFmActionOutcome.notAuthorizedYet
                : LastFmActionOutcome.done,
          );
      }
    } finally {
      if (isSilent && ref.mounted && generation == _generation) {
        ref.read(lastFmSilentCheckProvider.notifier).set(isRunning: false);
      }
      _endAction(generation);
    }
  }

  /// «Cancel» de la espera y «OK» de un fallo (§1.4).
  Future<LastFmActionResult> cancelPending() {
    return _deleteThenReload(
      (String baseUrl) => _repository.cancelPending(baseUrl: baseUrl),
    );
  }

  /// Desvincula la cuenta (§1.5, `D-66`).
  Future<LastFmActionResult> unlink() async {
    final LastFmActionResult result = await _deleteThenReload(
      (String baseUrl) => _repository.unlink(baseUrl: baseUrl),
    );
    // El servidor borró las escuchas con el vínculo: la lista vieja no puede
    // verse al revincular (M22 §9.5).
    if (result.outcome == LastFmActionOutcome.done && ref.mounted) {
      ref.invalidate(lastFmRecentProvider);
      ref.invalidate(lastFmRecentReadFailedProvider);
    }
    return result;
  }

  /// «Retry anyway» (M22 §2.3, §9.7). No es optimista: el recuento nuevo lo
  /// trae la respuesta. Con `409 lastfm_auth_error` o `lastfm_not_linked` el
  /// estado de la tarjeta está viejo y se relee.
  Future<LastFmActionResult> retryScrobbles() async {
    final int? generation = _beginAction();
    if (generation == null) {
      return _discarded;
    }
    try {
      final String? userId = _userId;
      final String? baseUrl = _baseUrl;
      if (baseUrl == null) {
        return _noConnection;
      }
      final int unconfirmedBefore = state.scrobbling?.unconfirmed ?? 0;
      final int discardedBefore = state.scrobbling?.discarded ?? 0;
      final LastFmResult<LastFmStatus> result = await _repository
          .retryScrobbles(baseUrl: baseUrl);
      if (!_isCurrent(generation, userId)) {
        return _discarded;
      }
      switch (result) {
        case LastFmFailure<LastFmStatus>(:final code):
          if (code == LastFmErrorCode.authError ||
              code == LastFmErrorCode.notLinked) {
            await refresh();
          }
          return _failed(code);
        case LastFmSuccess<LastFmStatus>(:final value):
          _apply(value);
          // Una fila fuera de ventana pasa a `dropped(unconfirmed_expired)` y no
          // se reintenta: aparece como aumento de `discarded` (§2.3).
          final int newlyDiscarded =
              (value.scrobbling?.discarded ?? discardedBefore) -
              discardedBefore;
          return LastFmActionResult(
            LastFmActionOutcome.done,
            queuedCount: (unconfirmedBefore - newlyDiscarded).clamp(
              0,
              unconfirmedBefore,
            ),
          );
      }
    } finally {
      _endAction(generation);
    }
  }

  /// Los dos `DELETE` responden `204` sin estado: se relee para pintar lo que
  /// el servidor dice, no lo que se supone.
  Future<LastFmActionResult> _deleteThenReload(
    Future<LastFmResult<void>> Function(String baseUrl) delete,
  ) async {
    final int? generation = _beginAction();
    if (generation == null) {
      return _discarded;
    }
    try {
      final String? userId = _userId;
      final String? baseUrl = _baseUrl;
      if (baseUrl == null) {
        return _noConnection;
      }
      final LastFmResult<void> deleted = await delete(baseUrl);
      if (!_isCurrent(generation, userId)) {
        return _discarded;
      }
      if (deleted case LastFmFailure<void>(:final code)) {
        return _failed(code);
      }
      final LastFmResult<LastFmStatus> reloaded = await _repository.status(
        baseUrl: baseUrl,
      );
      if (!_isCurrent(generation, userId)) {
        return _discarded;
      }
      if (reloaded case LastFmSuccess<LastFmStatus>(:final value)) {
        _apply(value);
      } else {
        // El `DELETE` salió bien: la tarjeta no puede seguir enseñando el estado
        // anterior. Se aplica lo que el servidor acaba de confirmar (204) y la
        // próxima lectura lo corrige si hiciera falta.
        _apply(_withoutLink(state));
      }
      return const LastFmActionResult(LastFmActionOutcome.done);
    } finally {
      _endAction(generation);
    }
  }

  /// Una sola acción a la vez (sin doble pulsación). Sube la generación para
  /// que una relectura anterior no pise el resultado de la acción.
  int? _beginAction() {
    if (_isActionRunning) {
      return null;
    }
    _isActionRunning = true;
    return ++_generation;
  }

  void _endAction(int generation) {
    // Si `build` reinició el controlador, el indicador ya no es de esta acción.
    if (generation == _generation) {
      _isActionRunning = false;
    }
  }

  /// Tras desvincular o cancelar, el servidor queda en `not_linked` sin
  /// pendiente ni fallo, pero con la misma instancia y atribución.
  LastFmStatus _withoutLink(LastFmStatus previous) => LastFmStatus(
    linkState: LastFmLinkState.notLinked,
    readiness: previous.readiness,
    attributionText: previous.attributionText,
    instance: previous.instance,
  );

  LastFmActionResult _failed(LastFmErrorCode code) =>
      LastFmActionResult(LastFmActionOutcome.failed, errorCode: code);

  void _apply(LastFmStatus status) {
    final bool hasChangedLink = status.linkState != state.linkState;
    // Un estado fresco de §2.1 no puede quedar bajo el aviso de fallo de lectura.
    ref.read(lastFmReadFailedProvider.notifier).set(hasFailed: false);
    // Cualquier lectura en vuelo es anterior a este estado.
    _readSequence++;
    state = status;
    if (hasChangedLink) {
      _invalidateDerivedProviders();
    }
  }

  /// Fuerza la disponibilidad de señales (`D-49`). El valor real lo aportará
  /// el historial de escucha (M22); hasta entonces sólo lo usan pruebas y
  /// capturas.
  @visibleForTesting
  void setReadiness(PersonalizationReadiness readiness) {
    state = state.copyWith(readiness: readiness);
    _invalidateDerivedProviders();
  }

  /// Único punto que conoce "quién depende de Last.fm". El patrón es
  /// reutilizable para cualquier integración futura que aporte señales de
  /// personalización: cuando exista una segunda fuente (por ejemplo, un
  /// historial de escucha local más rico), su controlador añadirá su
  /// propio método de invalidación análogo a este, y los providers
  /// derivados seguirán sin conocer de dónde vienen sus señales.
  void _invalidateDerivedProviders() {
    ref.invalidate(personalizedMixesProvider);
    ref.invalidate(recommendationsProvider);
  }
}

final NotifierProvider<LastFmController, LastFmStatus>
lastFmControllerProvider = NotifierProvider<LastFmController, LastFmStatus>(
  LastFmController.new,
);

/// Mixes personalizados derivados de las señales de Last.fm.
///
/// `D-14`: sin Last.fm vinculado no se generan recomendaciones ni mixes con
/// señales locales, así que este provider devuelve una lista vacía en vez
/// de fabricar contenido de relleno. `D-49`: con la cuenta vinculada pero
/// señales insuficientes (`warming`/`insufficient`), tampoco hay mixes
/// todavía.
///
/// Usa `ref.read`, no `ref.watch`, a propósito: como un cálculo real de
/// mixes sería costoso y no reactivo a cada frame, este provider solo se
/// recalcula cuando algo lo invalida explícitamente con `ref.invalidate`
/// (`D-15`), nunca porque `lastFmControllerProvider` haya cambiado de
/// valor por sí solo. Esa es la pieza que hace observable la invalidación
/// selectiva en los tests.
final Provider<List<Mix>> personalizedMixesProvider = Provider<List<Mix>>((
  Ref ref,
) {
  final LastFmStatus status = ref.read(lastFmControllerProvider);
  if (status.linkState != LastFmLinkState.linked ||
      status.readiness != PersonalizationReadiness.ready) {
    return const <Mix>[];
  }
  return List<Mix>.unmodifiable(mock_mixes.systemMixes);
});

/// Ids de pistas recomendadas a partir de las señales de Last.fm.
///
/// Hueco de dominio: no existe un modelo `Recommendation` propio en
/// `domain/`, así que este provider reutiliza el `Mix` de estrategia
/// `discovery` de `mock_mixes.dart` (semánticamente es justo eso: "picks
/// nuevos para ti basados en lo que ya escuchas") en vez de inventar un
/// tipo nuevo para este bloque. Igual que `personalizedMixesProvider`, usa
/// `ref.read` para que solo cambie cuando se invalide explícitamente.
final Provider<List<String>> recommendationsProvider = Provider<List<String>>((
  Ref ref,
) {
  final LastFmStatus status = ref.read(lastFmControllerProvider);
  if (status.linkState != LastFmLinkState.linked ||
      status.readiness != PersonalizationReadiness.ready) {
    return const <String>[];
  }
  return List<String>.unmodifiable(mock_mixes.discoveryMix.trackIds);
});
