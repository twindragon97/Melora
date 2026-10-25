/// Descargas reales del usuario (M14 C2): lo que dice `GET /me/downloads`,
/// sondeado mientras alguien lo está mirando.
///
/// Sustituyó a la simulación de `downloads_controller.dart`, retirada en C3b.
/// No hay catálogo simulado.
///
/// **Dos sondeos, dos pesos.** Una lista de 10k filas no viaja en cada pulso:
/// - [serverDownloadsSummaryProvider] pide `?view=summary` (cinco contadores)
///   y es lo único que escuchan las insignias de los dos shells
///   ([serverDownloadsBadgeProvider]).
/// - [serverDownloadsProvider] pide `?view=rows` y solo lo escucha la pantalla
///   de Descargas.
///
/// **Visibilidad.** Ambos providers son `autoDispose`: mientras un widget los
/// escucha existen y sondean; cuando el último deja de escuchar, Riverpod los
/// desecha y el sondeo muere con ellos. Es lo más simple que sirve a los dos
/// shells: no hay contador de referencias ni un provider `visible` que alguien
/// deba acordarse de bajar. Salir de la pantalla de Descargas suelta las filas
/// y deja solo el resumen de la insignia.
///
/// **Ciclo de vida.** Se pausa según `shouldPausePolling` (escritorio solo
/// con la ventana oculta; móvil con cualquier estado distinto de `resumed`) y
/// al reanudar se pide en el acto.
library;

import 'dart:async';
import 'dart:math' as math;

import 'package:flutter/widgets.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../app/layout_resolver.dart';
import '../data/api/downloads_repository.dart';
import '../data/api/downloads_responses.dart';
import '../data/api/realtime_channel.dart' show RealtimeOpen;
import 'download_sync_store.dart';
import 'polling_lifecycle.dart';
import 'realtime_channel_controller.dart';
import 'server_catalog_controller.dart'
    show AlbumPollScheduler, kAlbumPollMaxBackoff, realAlbumPollScheduler;
import 'session_controller.dart';
import 'sync_fallback_policy.dart';

/// Intervalo del sondeo de respaldo de Descargas sin nada en curso (ADR-0009
/// §1). Es lo único de los sondeos de M14 que sigue vivo: las listas y el
/// álbum externo se alimentan del almacén (M19 C8).
const Duration kDownloadsIdlePollInterval = Duration(seconds: 10);

/// Espera antes de releer una lectura que el almacén descartó por vieja.
const Duration kDiscardedReadRetryDelay = Duration(seconds: 1);

final Provider<AlbumPollScheduler> serverDownloadsPollSchedulerProvider =
    Provider<AlbumPollScheduler>((Ref ref) => realAlbumPollScheduler);

class ServerDownloadsState {
  const ServerDownloadsState({
    this.rows = const <DownloadListRow>[],
    this.isLoaded = false,
    this.hasError = false,
    this.version,
    this.summary,
    this.pausedByYou,
  });

  final List<DownloadListRow> rows;

  /// Ya llegó al menos una lista de este usuario.
  final bool isLoaded;

  /// La última lectura falló; [rows] conserva la última lista buena.
  final bool hasError;

  /// `version` de la lectura (M19); `null` si el servidor no la manda.
  final int? version;

  /// Contadores de la raíz de la respuesta; `null` si el servidor no los manda.
  final DownloadRowsSummary? summary;

  /// `paused_by_you` de la raíz; `null` si el servidor no lo manda.
  final bool? pausedByYou;

  List<DownloadListRow> rowsIn(DownloadRowState rowState) => <DownloadListRow>[
    for (final DownloadListRow row in rows)
      if (row.rowState == rowState) row,
  ];

  List<DownloadListRow> get matching => rowsIn(DownloadRowState.matching);
  List<DownloadListRow> get queued => rowsIn(DownloadRowState.queued);
  List<DownloadListRow> get downloading => rowsIn(DownloadRowState.downloading);
  List<DownloadListRow> get needsPick => rowsIn(DownloadRowState.needsPick);
  List<DownloadListRow> get failed => rowsIn(DownloadRowState.failed);

  bool get hasLiveRows =>
      downloading.isNotEmpty || queued.isNotEmpty || matching.isNotEmpty;

  ServerDownloadsState copyWith({
    List<DownloadListRow>? rows,
    bool? isLoaded,
    bool? hasError,
  }) => ServerDownloadsState(
    rows: rows ?? this.rows,
    isLoaded: isLoaded ?? this.isLoaded,
    hasError: hasError ?? this.hasError,
    version: version,
    summary: summary,
    pausedByYou: pausedByYou,
  );
}

class ServerDownloadsSummaryState {
  const ServerDownloadsSummaryState({
    this.summary = const DownloadRowsSummary(),
    this.isLoaded = false,
    this.hasError = false,
    this.version,
  });

  final DownloadRowsSummary summary;
  final bool isLoaded;
  final bool hasError;

  /// `version` de la lectura (M19); `null` si el servidor no la manda.
  final int? version;

  /// La cifra de la insignia (spec §5): descargándose, en cola e identificándose.
  int get activeCount => summary.activeCount;
}

class _LifecycleObserver with WidgetsBindingObserver {
  _LifecycleObserver(this._onChange);

  final void Function(AppLifecycleState state) _onChange;

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) => _onChange(state);
}

/// El sondeo común: sesión, generación, pausa por ciclo de vida, backoff.
/// Cada subclase dice qué pide y cómo lo guarda.
abstract class _PollingController<S> extends Notifier<S> {
  /// Sube al invalidarse (cierre de sesión, cambio de usuario). Riverpod
  /// reutiliza este mismo objeto: una petición que vuela de la sesión anterior
  /// comprueba esta cuenta antes de escribir.
  int _generation = 0;

  /// Identifica el sondeo programado vigente. Reanudar lo invalida para que un
  /// temporizador viejo no abra una segunda cadena de sondeos.
  int _pollToken = 0;

  bool _isPaused = false;
  bool _isReading = false;

  /// La lectura más reciente en vuelo, para quien quiera esperarla en vez de
  /// lanzar otra ([refreshUnlessReading]).
  Future<void>? _readInFlight;

  /// Número de la última lectura lanzada y de la última aplicada: `refresh()`
  /// lanza otra con la anterior aún en vuelo, y la más vieja no debe pisar el
  /// resultado de la más nueva si termina después.
  int _readSequence = 0;
  int _appliedReadSequence = 0;
  int _consecutiveErrors = 0;

  /// Ya se programó la relectura de una lectura descartada: una segunda
  /// descartada vuelve a la cadencia normal en vez de encadenar relecturas.
  bool _hasRereadAfterDiscard = false;
  _LifecycleObserver? _observer;

  S get initialState;

  /// Pide una vez. Devuelve el estado nuevo si llegó, o `null` si falló.
  Future<S?> fetch(String baseUrl);

  S withError(S current);

  @override
  S build() {
    // Al principio: lo que se registre después de un `await` o de un `return`
    // temprano no se desharía.
    ref.onDispose(() {
      _generation++;
      _pollToken++;
      _isPaused = false;
      _isReading = false;
      _consecutiveErrors = 0;
      _hasRereadAfterDiscard = false;
      final _LifecycleObserver? observer = _observer;
      if (observer != null) {
        WidgetsBinding.instance.removeObserver(observer);
        _observer = null;
      }
    });

    final String? userId = ref.watch(
      sessionControllerProvider.select((SessionState s) => s.user?.id),
    );
    if (userId == null) {
      return initialState;
    }

    final _LifecycleObserver observer = _LifecycleObserver(onLifecycleChanged);
    _observer = observer;
    WidgetsBinding.instance.addObserver(observer);
    _isPaused = shouldPausePolling(
      WidgetsBinding.instance.lifecycleState ?? AppLifecycleState.resumed,
      ref.read(meloraShellProvider),
    );
    listenToCadence();
    final int generation = _generation;
    final S? seed = seedFromStore();
    if (seed != null) {
      // El canal ya dio la foto: no se lee al montar, pero el respaldo sigue
      // programado.
      if (!_isPaused) {
        scheduleMicrotask(() => _scheduleNext(generation));
      }
      return seed;
    }
    if (!_isPaused) {
      // No se escribe `state` durante `build`.
      scheduleMicrotask(() => _poll(generation));
    }
    return initialState;
  }

  /// El estado inicial cuando el almacén ya tiene lo que la primera lectura
  /// traería; `null` si hay que leer.
  S? seedFromStore() => null;

  /// Público para las pruebas; en producción lo llama el observador.
  void onLifecycleChanged(AppLifecycleState lifecycle) {
    applyPollingLifecycle(
      lifecycle,
      ref.read(meloraShellProvider),
      pause: () {
        _isPaused = true;
        _pollToken++;
      },
      resume: () {
        if (!_isPaused) {
          return;
        }
        _isPaused = false;
        _pollToken++;
        unawaited(_poll(_generation));
      },
    );
  }

  /// Vuelve a pedir ahora, p. ej. tras una acción propia. Descarta una
  /// lectura en vuelo y el temporizador pendiente.
  Future<void> refresh() {
    _hasRereadAfterDiscard = false;
    _pollToken++;
    _isReading = false;
    return _poll(_generation);
  }

  /// Como [refresh], pero si ya hay una lectura en vuelo espera a ésa en vez de
  /// lanzar otra ni tocar el temporizador: varias pantallas que piden a la vez
  /// no multiplican las peticiones.
  Future<void> refreshUnlessReading() => _readInFlight ?? refresh();

  /// Lecturas que de verdad han empezado: `refresh()` puede salir sin leer.
  int get readsStarted => _readSequence;

  /// Lecturas que de verdad han llegado al estado: una que falló (queda
  /// `hasError`) o una que el almacén admitió. Una descartada por vieja no
  /// cuenta: quien espera un dato fresco no debe darla por buena.
  int get readsLanded => _landedReads;
  int _landedReads = 0;

  Future<void> _poll(int generation) async {
    final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
    if (generation != _generation ||
        _isPaused ||
        _isReading ||
        baseUrl == null) {
      return;
    }
    _isReading = true;
    final int readSequence = ++_readSequence;
    final Completer<void> done = Completer<void>();
    _readInFlight = done.future;
    try {
      final S? next = await fetch(baseUrl);
      if (!ref.mounted ||
          generation != _generation ||
          readSequence < _appliedReadSequence) {
        return;
      }
      _appliedReadSequence = readSequence;
      _isReading = false;
      if (next == null) {
        _consecutiveErrors++;
        _hasRereadAfterDiscard = false;
        _landedReads++;
        state = withError(state);
      } else {
        _consecutiveErrors = 0;
        if (onReadAccepted(next)) {
          _landedReads++;
          _hasRereadAfterDiscard = false;
          state = next;
        } else if (!_hasRereadAfterDiscard) {
          _hasRereadAfterDiscard = true;
          _scheduleReread(generation);
          return;
        } else {
          _hasRereadAfterDiscard = false;
        }
      }
      _scheduleNext(generation);
    } finally {
      if (identical(_readInFlight, done.future)) {
        _readInFlight = null;
      }
      done.complete();
    }
  }

  /// Tras errores seguidos, espera creciente hasta [kAlbumPollMaxBackoff].
  Duration get _backoffDelay {
    final int factor = 1 << math.min(_consecutiveErrors, 4);
    final Duration backoff = kDownloadsIdlePollInterval * factor;
    return backoff > kAlbumPollMaxBackoff ? kAlbumPollMaxBackoff : backoff;
  }

  /// La cadencia la manda [syncFallbackPolicyProvider] (M19 C4): sin sondeo
  /// (`null`) ni se programa ni se deja un temporizador viejo vivo.
  Duration? get nextDelay {
    final Duration? interval = ref.read(syncFallbackPolicyProvider).interval;
    if (interval == null) {
      return null;
    }
    if (_consecutiveErrors == 0) {
      return interval;
    }
    // Un error nunca acelera el sondeo: con el canal abierto la cadencia sana
    // es más lenta que el backoff inicial.
    final Duration backoff = _backoffDelay;
    return backoff > interval ? backoff : interval;
  }

  /// Al pasar a tener intervalo se lee ya, y un cambio de intervalo reprograma.
  void listenToCadence() {
    ref.listen<Duration?>(
      syncFallbackPolicyProvider.select((SyncFallbackDecision d) => d.interval),
      (Duration? previous, Duration? next) {
        if (next == null) {
          _pollToken++;
        } else if (previous == null) {
          unawaited(refreshUnlessReading());
        } else if (!_isPaused && !_isReading) {
          _scheduleNext(_generation);
        }
      },
    );
  }

  /// Se llama con cada lectura que se aplica, antes de guardarla en `state`.
  /// Devuelve `false` si el almacén la descartó por vieja: entonces no es el
  /// estado del controlador (no marca `isLoaded`) y se programa una relectura.
  bool onReadAccepted(S next) => true;

  /// Relectura breve, una sola vez, tras una lectura que el almacén descartó.
  void _scheduleReread(int generation) {
    if (nextDelay == null) {
      return;
    }
    final int token = ++_pollToken;
    ref.read(serverDownloadsPollSchedulerProvider)(
      kDiscardedReadRetryDelay,
      () {
        if (token == _pollToken && ref.mounted) {
          unawaited(_poll(generation));
        }
      },
    );
  }

  void _scheduleNext(int generation) {
    if (_isPaused) {
      return;
    }
    // Antes de tomar el número: leer la política puede disparar su oyente, que
    // reprograma por su cuenta y no debe dejar este temporizador como viejo.
    final Duration? delay = nextDelay;
    final int token = ++_pollToken;
    if (delay == null) {
      return;
    }
    ref.read(serverDownloadsPollSchedulerProvider)(delay, () {
      if (token == _pollToken && ref.mounted) {
        unawaited(_poll(generation));
      }
    });
  }
}

/// Solo contadores: lo que sondean las insignias.
class ServerDownloadsSummaryController
    extends _PollingController<ServerDownloadsSummaryState> {
  @override
  ServerDownloadsSummaryState get initialState =>
      const ServerDownloadsSummaryState();

  @override
  ServerDownloadsSummaryState withError(ServerDownloadsSummaryState current) =>
      ServerDownloadsSummaryState(
        summary: current.summary,
        isLoaded: current.isLoaded,
        hasError: true,
        version: current.version,
      );

  /// El almacén recibe el resumen bajo su suelo; filas y lotes no se tocan.
  @override
  bool onReadAccepted(ServerDownloadsSummaryState next) {
    return ref
        .read(downloadSyncStoreProvider.notifier)
        .applySummary(version: next.version, summary: next.summary);
  }

  @override
  Future<ServerDownloadsSummaryState?> fetch(String baseUrl) async {
    final DownloadSummaryResult result = await ref
        .read(downloadRowsRepositoryProvider)
        .listDownloadSummary(baseUrl: baseUrl);
    return switch (result) {
      DownloadSummarySuccess(:final summary, :final version) =>
        ServerDownloadsSummaryState(
          summary: summary,
          isLoaded: true,
          version: version,
        ),
      DownloadSummaryFailure() => null,
    };
  }
}

/// La lista completa: solo mientras la pantalla de Descargas está a la vista.
class ServerDownloadsController
    extends _PollingController<ServerDownloadsState> {
  @override
  ServerDownloadsState get initialState => const ServerDownloadsState();

  @override
  ServerDownloadsState withError(ServerDownloadsState current) =>
      current.copyWith(hasError: true);

  /// Canal abierto y foto en el almacén (R14-M3): la pantalla monta con esas
  /// filas, ya cargadas, sin pedir `view=rows`.
  @override
  ServerDownloadsState? seedFromStore() {
    final DownloadSyncState sync = ref.read(downloadSyncStoreProvider);
    if (ref.read(realtimeChannelControllerProvider) is! RealtimeOpen ||
        !sync.hasRowsSnapshot) {
      return null;
    }
    return ServerDownloadsState(
      rows: sync.rows.values.toList(),
      isLoaded: true,
      version: sync.rowsFloor,
      summary: sync.summary,
    );
  }

  /// El almacén recibe la misma lectura que la pantalla. El resumen es el de la
  /// raíz de la respuesta; solo si falta se deriva de las filas. Los lotes no
  /// vienen aquí: `null` conserva los que puso el canal.
  @override
  bool onReadAccepted(ServerDownloadsState next) {
    return ref
        .read(downloadSyncStoreProvider.notifier)
        .applySnapshot(
          version: next.version,
          rows: next.rows,
          pausedByYou: next.pausedByYou,
          summary:
              next.summary ??
              DownloadRowsSummary(
                downloading: next.downloading.length,
                queued: next.queued.length,
                matching: next.matching.length,
                needsPick: next.needsPick.length,
                failed: next.failed.length,
              ),
        );
  }

  @override
  Future<ServerDownloadsState?> fetch(String baseUrl) async {
    final DownloadListResult result = await ref
        .read(downloadRowsRepositoryProvider)
        .listDownloadRows(baseUrl: baseUrl);
    return switch (result) {
      DownloadListSuccess(:final response) => ServerDownloadsState(
        rows: response.rows,
        isLoaded: true,
        version: response.version,
        summary: response.summary,
        pausedByYou: response.pausedByYou,
      ),
      DownloadListFailure() => null,
    };
  }

  /// Cancela una fila con job. Una fila sin job (lote o externa) no se cancela
  /// desde aquí (spec §19.1): no sale ninguna petición y devuelve `false`.
  Future<bool> cancel(DownloadListRow row) async {
    final String? jobId = row.jobId;
    final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
    if (jobId == null || baseUrl == null) {
      return false;
    }
    final DownloadSyncStore syncStore = ref.read(
      downloadSyncStoreProvider.notifier,
    );
    final SessionController session = ref.read(
      sessionControllerProvider.notifier,
    );
    final String? requesterId = session.signedInUserId;
    final int generation = _generation;
    final CancelDownloadResult result = await ref
        .read(downloadsRepositoryProvider)
        .cancelDownload(baseUrl: baseUrl, jobId: jobId);
    // El servidor aplicó la acción aunque el usuario ya haya salido de la
    // pantalla: el suelo sube con la guarda de usuario, no con la de montaje
    // (M19 C4j).
    if (session.signedInUserId != requesterId) {
      return false;
    }
    if (result case CancelDownloadSuccess(:final response)) {
      syncStore.applyActionResponse(version: response.version, rows: true);
    }
    if (!ref.mounted || generation != _generation) {
      return false;
    }
    final bool succeeded = result is CancelDownloadSuccess;
    if (succeeded) {
      await refresh();
    }
    return succeeded;
  }

  /// "Try again" sobre una fila fallida: `POST /me/downloads` con
  /// `on_failed: retry`. Una fila sin pista o variante no se puede reintentar.
  Future<bool> retry(DownloadListRow row) async {
    final String? trackId = row.trackId;
    final String? variantKey = row.variantKey;
    final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
    if (!row.canRetry ||
        trackId == null ||
        variantKey == null ||
        baseUrl == null) {
      return false;
    }
    final DownloadSyncStore syncStore = ref.read(
      downloadSyncStoreProvider.notifier,
    );
    final SessionController session = ref.read(
      sessionControllerProvider.notifier,
    );
    final String? requesterId = session.signedInUserId;
    final int generation = _generation;
    final RequestDownloadResult result = await ref
        .read(downloadRetryRepositoryProvider)
        .retryFailedDownload(
          baseUrl: baseUrl,
          trackId: trackId,
          variantKey: variantKey,
          origin: explicitDownloadOrigin,
        );
    if (session.signedInUserId != requesterId) {
      return false;
    }
    if (result case RequestDownloadSuccess(:final response)) {
      syncStore.applyActionResponse(
        version: response.version,
        answeredKey: row.key,
        rows: true,
      );
    }
    if (!ref.mounted || generation != _generation) {
      return false;
    }
    final bool succeeded = result is RequestDownloadSuccess;
    if (succeeded) {
      await refresh();
    }
    return succeeded;
  }
}

final NotifierProvider<ServerDownloadsController, ServerDownloadsState>
serverDownloadsProvider =
    NotifierProvider.autoDispose<
      ServerDownloadsController,
      ServerDownloadsState
    >(ServerDownloadsController.new);

final NotifierProvider<
  ServerDownloadsSummaryController,
  ServerDownloadsSummaryState
>
serverDownloadsSummaryProvider =
    NotifierProvider.autoDispose<
      ServerDownloadsSummaryController,
      ServerDownloadsSummaryState
    >(ServerDownloadsSummaryController.new);

/// Insignia de Descargas de los dos shells: descargándose más en cola, del
/// resumen del servidor. Escucharla mantiene vivo solo el sondeo del resumen.
///
/// La cifra sale del [downloadSyncStoreProvider] (la misma que ven las listas y
/// el canal) en cuanto el almacén ha visto alguna versión; hasta entonces, del
/// último resumen del controlador.
final Provider<int> serverDownloadsBadgeProvider = Provider.autoDispose<int>((
  Ref ref,
) {
  final int controllerCount = ref.watch(
    serverDownloadsSummaryProvider.select(
      (ServerDownloadsSummaryState s) => s.activeCount,
    ),
  );
  final int? storeCount = ref.watch(
    downloadSyncStoreProvider.select(
      (DownloadSyncState s) =>
          s.summaryFloor == null ? null : s.summary.activeCount,
    ),
  );
  return storeCount ?? controllerCount;
});
