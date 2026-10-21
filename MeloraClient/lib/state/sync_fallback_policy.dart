/// Cadencias de respaldo del sincronizado de descargas (M19 C3a, spec §3).
///
/// El canal en tiempo real es la vía principal; esto decide cuándo hace falta
/// un sondeo además de él y cuándo avisar al usuario de que el canal lleva
/// tiempo caído («Live updates paused», D-226).
///
/// - Canal abierto: sondeo de respaldo cada [kFallbackIntervalChannelOpen].
/// - Sin canal: [kFallbackIntervalInFlight] si hay algo en vuelo y
///   [kFallbackIntervalIdle] si no.
/// - Solo con la pantalla de descargas (o el badge) visible y la app en
///   primer plano; si no, no hay sondeo.
///
/// [decideFallback] es pura; [SyncFallbackPolicy] solo le da los datos y un
/// reloj inyectable. Quien sondea (C3b/C4) lee el intervalo; este fichero no
/// hace red.
library;

import 'dart:math' as math;

import 'package:flutter/widgets.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../app/layout_resolver.dart';
import '../data/api/downloads_responses.dart';
import '../data/api/realtime_channel.dart';
import '../domain/bulk.dart';
import 'download_sync_store.dart';
import 'polling_lifecycle.dart';
import 'realtime_channel_controller.dart';
import 'session_controller.dart';

const Duration kFallbackIntervalChannelOpen = Duration(seconds: 30);
const Duration kFallbackIntervalInFlight = Duration(seconds: 2);
const Duration kFallbackIntervalIdle = Duration(seconds: 4);

/// Tiempo seguido sin canal a partir del cual se muestra el aviso. Se exige
/// *más de* este plazo, no justo este plazo.
const Duration kPausedIndicatorAfter = Duration(minutes: 3);

class SyncFallbackDecision {
  const SyncFallbackDecision({
    required this.interval,
    required this.showPausedIndicator,
  });

  /// `null`: no hay sondeo de respaldo.
  final Duration? interval;
  final bool showPausedIndicator;

  @override
  bool operator ==(Object other) =>
      other is SyncFallbackDecision &&
      other.interval == interval &&
      other.showPausedIndicator == showPausedIndicator;

  @override
  int get hashCode => Object.hash(interval, showPausedIndicator);

  @override
  String toString() =>
      'SyncFallbackDecision($interval, paused: $showPausedIndicator)';
}

/// ¿Cuenta este estado como «canal caído» para el aviso?
///
/// - [RealtimeConnecting] y [RealtimeRetrying]: caída (aún no hay canal).
/// - [RealtimeUnavailable]: caída, sea cual sea el código. Es una avería
///   (servidor sin `/events`, sin permiso...) y el usuario no recibe tiempo
///   real; tras 3 minutos el aviso es veraz.
/// - [RealtimeDisplaced]: no. Otra sesión ocupó el canal a propósito; no es
///   una avería y avisar sería ruido.
/// - [RealtimeStopped]: no. Sin sesión o pausado por el ciclo de vida.
/// - [RealtimeOpen]: no, evidentemente.
bool isChannelDown(RealtimeConnectionState state) => switch (state) {
  RealtimeConnecting() || RealtimeRetrying() || RealtimeUnavailable() => true,
  RealtimeOpen() || RealtimeStopped() || RealtimeDisplaced() => false,
};

/// [downSince] es el instante en que el canal empezó a estar caído sin
/// interrupción (`null` si no lo está); lo mantiene quien llama.
SyncFallbackDecision decideFallback({
  required RealtimeConnectionState channelState,
  required bool hasInFlight,
  required bool downloadsVisible,
  required bool appInForeground,
  required DateTime? downSince,
  required DateTime now,
}) {
  final bool showPausedIndicator =
      isChannelDown(channelState) &&
      downSince != null &&
      now.difference(downSince) > kPausedIndicatorAfter;

  if (!downloadsVisible || !appInForeground) {
    return SyncFallbackDecision(
      interval: null,
      showPausedIndicator: showPausedIndicator,
    );
  }
  final Duration interval = switch (channelState) {
    RealtimeOpen() => kFallbackIntervalChannelOpen,
    _ => hasInFlight ? kFallbackIntervalInFlight : kFallbackIntervalIdle,
  };
  return SyncFallbackDecision(
    interval: interval,
    showPausedIndicator: showPausedIndicator,
  );
}

/// Reloj inyectable para probar los 3 minutos sin esperarlos.
final Provider<DateTime Function()> syncClockProvider =
    Provider<DateTime Function()>((Ref ref) => DateTime.now);

/// Si la pantalla de descargas (o el badge) está a la vista. Lo escribe la UI
/// (C3b); aquí solo se lee.
final NotifierProvider<DownloadsVisibility, bool> downloadsVisibleProvider =
    NotifierProvider<DownloadsVisibility, bool>(DownloadsVisibility.new);

class DownloadsVisibility extends Notifier<bool> {
  /// Pantallas de Descargas a la vista. Es un contador y no un booleano porque
  /// al alternar móvil/escritorio el `false` del `dispose` de una pantalla puede
  /// llegar después del `true` de la otra.
  int _visibleScreens = 0;

  @override
  bool build() {
    _visibleScreens = 0;
    return false;
  }

  void setVisible(bool visible) {
    _visibleScreens = visible
        ? _visibleScreens + 1
        : math.max(0, _visibleScreens - 1);
    state = _visibleScreens > 0;
  }

  /// `false` cuando el contenedor ya se descartó: una escritura diferida desde
  /// la UI (el desmontaje de la pantalla) ya no debe tocar el estado.
  bool get isAlive => ref.mounted;
}

/// Si la insignia de Descargas de un shell se ha montado alguna vez. Es un
/// booleano que solo sube: los shells viven mientras hay sesión, y un `false`
/// escrito al desmontarlos no aporta nada (la sesión lo gobierna) mientras que
/// un contador se desfasaría al alternar móvil/escritorio.
final NotifierProvider<DownloadsBadgeShown, bool> downloadsBadgeShownProvider =
    NotifierProvider<DownloadsBadgeShown, bool>(DownloadsBadgeShown.new);

class DownloadsBadgeShown extends Notifier<bool> {
  @override
  bool build() => false;

  void markShown() {
    state = true;
  }

  /// `false` cuando el contenedor ya se descartó.
  bool get isAlive => ref.mounted;
}

final NotifierProvider<SyncFallbackPolicy, SyncFallbackDecision>
syncFallbackPolicyProvider =
    NotifierProvider<SyncFallbackPolicy, SyncFallbackDecision>(
      SyncFallbackPolicy.new,
    );

class _LifecycleObserver with WidgetsBindingObserver {
  _LifecycleObserver(this._onChange);

  final void Function(AppLifecycleState state) _onChange;

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) => _onChange(state);
}

class SyncFallbackPolicy extends Notifier<SyncFallbackDecision> {
  DateTime? _downSince;
  bool? _appInForeground;
  RealtimeCancel? _cancelIndicatorTimer;
  _LifecycleObserver? _observer;

  @override
  SyncFallbackDecision build() {
    // Lo primero: lo que se registre tras un `return` temprano no se desharía.
    ref.onDispose(() {
      _cancelIndicatorTimer?.call();
      _cancelIndicatorTimer = null;
      final _LifecycleObserver? observer = _observer;
      if (observer != null) {
        WidgetsBinding.instance.removeObserver(observer);
        _observer = null;
      }
    });

    final _LifecycleObserver observer = _LifecycleObserver(onLifecycleChanged);
    _observer = observer;
    WidgetsBinding.instance.addObserver(observer);
    // Solo en la primera construcción: las siguientes (invalidaciones) deben
    // conservar lo que haya dicho el observador.
    final bool appInForeground = _appInForeground ??= !shouldPausePolling(
      WidgetsBinding.instance.lifecycleState ?? AppLifecycleState.resumed,
      ref.read(meloraShellProvider),
    );

    final RealtimeConnectionState channelState = ref.watch(
      realtimeChannelControllerProvider,
    );
    final bool signedIn = ref.watch(
      sessionControllerProvider.select((SessionState s) => s.user != null),
    );
    final bool downloadsVisible =
        ref.watch(downloadsVisibleProvider) ||
        ref.watch(downloadsBadgeShownProvider);
    final bool hasInFlight = ref.watch(
      downloadSyncStoreProvider.select(_hasInFlight),
    );

    final DateTime now = ref.read(syncClockProvider)();
    _downSince = isChannelDown(channelState) ? (_downSince ?? now) : null;

    final SyncFallbackDecision decision = decideFallback(
      channelState: channelState,
      hasInFlight: hasInFlight,
      // Sin sesión no hay nada que sondear aunque la pantalla esté montada.
      downloadsVisible: downloadsVisible && signedIn,
      appInForeground: appInForeground,
      downSince: _downSince,
      now: now,
    );
    _scheduleIndicator(decision, now);
    return decision;
  }

  /// Público para las pruebas; en producción lo llama el observador.
  void onLifecycleChanged(AppLifecycleState lifecycle) {
    _appInForeground = !shouldPausePolling(
      lifecycle,
      ref.read(meloraShellProvider),
    );
    ref.invalidateSelf();
  }

  /// Hay algo en vuelo si alguna fila está en matching/queued/downloading o
  /// algún lote sigue activo.
  static bool _hasInFlight(DownloadSyncState sync) {
    for (final DownloadListRow row in sync.rows.values) {
      switch (row.rowState) {
        case DownloadRowState.matching:
        case DownloadRowState.queued:
        case DownloadRowState.downloading:
          return true;
        case DownloadRowState.needsPick:
        case DownloadRowState.failed:
          break;
      }
    }
    return sync.bulks.any(
      (Map<String, Object?> bulk) => BulkState.fromWire(bulk['state']).isActive,
    );
  }

  /// El aviso depende del paso del tiempo, no de un cambio de estado: se
  /// programa un único recálculo para cuando se cumpla el plazo.
  void _scheduleIndicator(SyncFallbackDecision decision, DateTime now) {
    _cancelIndicatorTimer?.call();
    _cancelIndicatorTimer = null;
    final DateTime? downSince = _downSince;
    if (downSince == null || decision.showPausedIndicator) {
      return;
    }
    // Un microsegundo más: el aviso exige *más de* el plazo.
    final Duration remaining =
        kPausedIndicatorAfter -
        now.difference(downSince) +
        const Duration(microseconds: 1);
    _cancelIndicatorTimer = ref.read(realtimeSchedulerProvider)(remaining, () {
      if (ref.mounted) {
        ref.invalidateSelf();
      }
    });
  }
}
