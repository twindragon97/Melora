/// Refresco del estado del vínculo con Last.fm sin reiniciar la app (M21 C4,
/// `m21-lastfm-link.md` §4.4, D-15 y D-288.3).
///
/// La vuelta de Last.fm se detecta por tiempo real, sin *deep link*. Relee el
/// estado (`LastFmController.refresh`, que invalida los providers derivados al
/// cambiar el vínculo) cuando:
///
/// 1. llega `account.link_changed` de `lastfm` (el aviso no lleva datos);
/// 2. el canal se reconecta (`hello`): pudo perderse un aviso;
///    En 1 (de `lastfm`) y `lastfm.loved_sync.changed` (M22b) se avisa además a
///    la vista de Liked Songs, si está montada, agrupando avisos seguidos
///    (el `hello` ya lo cubre la propia vista);
/// 3. la app vuelve a primer plano con un pendiente abierto: confirma en
///    silencio (D-290) en vez de releer;
/// 4. hay un pendiente y el canal no está abierto: sondeo de respaldo cada
///    [lastFmBackupInterval] que se para solo al dejar de haber pendiente.
///
/// Las relecturas se agrupan: como mucho una en vuelo y una pendiente.
library;

import 'dart:async';

import 'package:flutter/widgets.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/realtime_channel.dart';
import '../data/api/realtime_events.dart';
import '../domain/lastfm.dart';
import 'coalesced_reread.dart';
import 'lastfm_controller.dart';
import 'lastfm_recent_controller.dart';
import 'realtime_channel_controller.dart';
import 'session_controller.dart';
import 'session_ending.dart';

/// Cada cuánto se relee un pendiente cuando no hay canal.
const Duration lastFmBackupInterval = Duration(seconds: 5);

/// Separación mínima entre dos confirmaciones por primer plano; coincide con el
/// sondeo rápido del servidor, que limita `confirm` a 12 por minuto y usuario.
const Duration lastFmForegroundConfirmGap = Duration(seconds: 5);

final Provider<DateTime Function()> lastFmSyncClockProvider =
    Provider<DateTime Function()>((Ref ref) => DateTime.now);

/// Ventana de agrupación de las relecturas de Liked Songs por avisos de la
/// sincronización de «loved» (D-318).
const Duration lovedSyncLikedRereadDelay = Duration(seconds: 1);

/// Identificador de Last.fm en `account.link_changed`.
const String lastFmProviderName = 'lastfm';

typedef LastFmBackupScheduler =
    void Function(Duration delay, void Function() onElapsed);

void realLastFmBackupScheduler(Duration delay, void Function() onElapsed) {
  Timer(delay, onElapsed);
}

final Provider<LastFmBackupScheduler> lastFmBackupSchedulerProvider =
    Provider<LastFmBackupScheduler>((Ref ref) => realLastFmBackupScheduler);

/// Aviso «Liked cambió en el servidor» (R104): sube un contador que sólo
/// escucha la vista de Liked mientras está montada.
final NotifierProvider<LikedRereadNotice, int> likedRereadNoticeProvider =
    NotifierProvider<LikedRereadNotice, int>(LikedRereadNotice.new);

class LikedRereadNotice extends Notifier<int> {
  @override
  int build() => 0;

  void publish() => state++;
}

final NotifierProvider<LastFmSync, void> lastFmSyncProvider =
    NotifierProvider<LastFmSync, void>(LastFmSync.new);

class LastFmSync extends Notifier<void> with WidgetsBindingObserver {
  StreamSubscription<RealtimeEvent>? _subscription;
  late CoalescedReread _reread;
  bool _isBackupScheduled = false;
  bool _isLikedRereadScheduled = false;

  /// Sube en cada `build`: Riverpod conserva la instancia al cambiar de
  /// usuario, así que un temporizador de la sesión anterior debe descartarse.
  int _epoch = 0;

  DateTime? _lastForegroundConfirm;
  DateTime? _lastForegroundRead;

  @override
  void build() {
    _epoch++;
    _lastForegroundRead = null;
    _lastForegroundConfirm = null;
    _isBackupScheduled = false;
    _isLikedRereadScheduled = false;
    _reread = CoalescedReread(_readStatusAndRecent);
    WidgetsBinding.instance.addObserver(this);
    ref.onDispose(() {
      WidgetsBinding.instance.removeObserver(this);
      unawaited(_subscription?.cancel());
      _subscription = null;
    });
    final String? userId = ref.watch(
      sessionControllerProvider.select((SessionState s) => s.user?.id),
    );
    if (userId == null || ref.watch(sessionEndingProvider)) {
      return;
    }
    ref.listen<LastFmLinkState>(
      lastFmControllerProvider.select((LastFmStatus s) => s.linkState),
      (LastFmLinkState? _, LastFmLinkState next) {
        if (next == LastFmLinkState.pending) {
          _scheduleBackup();
        }
      },
      // Reconstruido ya en `pending`, el cambio no volverá a saltar.
      fireImmediately: true,
    );
    ref.read(realtimeChannelControllerProvider);
    _subscription = ref
        .read(realtimeChannelControllerProvider.notifier)
        .events
        .listen(_onEvent);
  }

  /// §2.1 y, si hay vínculo, §2.2 (M22 §2.6): los recuentos y las escuchas
  /// recientes cambian juntos. Dentro del agrupador: una ráfaga no solapa lecturas.
  Future<void> _readStatusAndRecent() async {
    final int epoch = _epoch;
    await ref.read(lastFmControllerProvider.notifier).refresh();
    if (!ref.mounted || epoch != _epoch) {
      return;
    }
    final LastFmLinkState linkState = ref
        .read(lastFmControllerProvider)
        .linkState;
    if (linkState == LastFmLinkState.linked ||
        linkState == LastFmLinkState.authError) {
      await ref.read(lastFmRecentProvider.notifier).load();
    }
  }

  bool get _hasLink {
    final LastFmLinkState linkState = ref
        .read(lastFmControllerProvider)
        .linkState;
    return linkState == LastFmLinkState.linked ||
        linkState == LastFmLinkState.authError;
  }

  bool get _hasPending =>
      ref.read(lastFmControllerProvider).linkState == LastFmLinkState.pending;

  /// Un pendiente pasado de `expiresAt` ya no se resuelve solo: se deja de
  /// sondear aunque el servidor no conteste y el estado no cambie.
  bool get _isBackupWorthwhile {
    final LastFmPending? pending = ref.read(lastFmControllerProvider).pending;
    return _hasPending &&
        (pending == null || !DateTime.now().isAfter(pending.expiresAt));
  }

  void _onEvent(RealtimeEvent event) {
    switch (event) {
      case AccountLinkChangedEvent(:final provider):
        if (provider == lastFmProviderName) {
          unawaited(_reread.request());
          _scheduleLikedReread();
        }
      case RealtimeHello():
        unawaited(_reread.request());
      case LovedSyncChangedEvent():
        unawaited(_reread.request());
        _scheduleLikedReread();
      case LastFmScrobblingChangedEvent():
      case PersonalizationStatusChangedEvent():
        unawaited(_reread.request());
      case DownloadsSnapshotEvent():
      case DownloadsChangedEvent():
      case DownloadProgressEvent():
      case AdminDownloadsQueueChangedEvent():
      case AdminDownloadsAccountChangedEvent():
      case AdminDownloadProgressEvent():
      case ArtworkChangedEvent():
      case PlaylistImportChangedEvent():
      case PersonalizationInvalidatedEvent():
      case AccountStatusChangedEvent():
      case AccountPermissionsChangedEvent():
      case SessionRevokedEvent():
      case ReauthorizeRequiredEvent():
      case StreamClosingEvent():
        break;
    }
  }

  /// Liked Songs cambia cuando el servidor aplica un «loved» (D-318) o el
  /// vínculo de Last.fm cambia sin aviso de progreso (R97). Aquí sólo se
  /// publica el aviso ([likedRereadNoticeProvider]); la relectura la hace la
  /// vista de Liked si está montada (R104). Sin vista, nadie relee: al abrirla
  /// ya lee (D-195). El primer aviso abre una ventana de
  /// [lovedSyncLikedRereadDelay] y los demás se absorben en ella.
  void _scheduleLikedReread() {
    if (_isLikedRereadScheduled) {
      return;
    }
    _isLikedRereadScheduled = true;
    final int epoch = _epoch;
    ref.read(lastFmBackupSchedulerProvider)(lovedSyncLikedRereadDelay, () {
      if (!ref.mounted || epoch != _epoch) {
        return;
      }
      _isLikedRereadScheduled = false;
      ref.read(likedRereadNoticeProvider.notifier).publish();
    });
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed && ref.mounted && _hasLink) {
      // En Windows cada cambio de foco emite `resumed`: mismo tope que la
      // confirmación.
      final DateTime now = ref.read(lastFmSyncClockProvider)();
      final DateTime? last = _lastForegroundRead;
      if (last == null || now.difference(last) >= lastFmForegroundConfirmGap) {
        _lastForegroundRead = now;
        unawaited(_reread.request());
      }
      return;
    }
    if (state == AppLifecycleState.resumed && ref.mounted && _hasPending) {
      // En Windows cada cambio de foco emite `resumed`; el servidor limita
      // `confirm` por usuario, así que no se confirma más de una vez por tramo.
      final DateTime now = ref.read(lastFmSyncClockProvider)();
      final DateTime? last = _lastForegroundConfirm;
      if (last != null && now.difference(last) < lastFmForegroundConfirmGap) {
        return;
      }
      _lastForegroundConfirm = now;
      // D-290: Last.fm no devuelve el navegador a la app, así que al volver se
      // confirma sola. Se ignora el resultado: «aún no autorizado» no se avisa
      // (sólo el botón lo hace) y `confirm` ya descarta la llamada si hay otra
      // acción en curso o la sesión cambió.
      unawaited(
        ref.read(lastFmControllerProvider.notifier).confirm(isSilent: true),
      );
    }
  }

  /// Respaldo sin canal: se reprograma mientras haya pendiente y calla cuando
  /// ya no lo hay.
  void _scheduleBackup() {
    if (_isBackupScheduled) {
      return;
    }
    _isBackupScheduled = true;
    final int epoch = _epoch;
    ref.read(lastFmBackupSchedulerProvider)(lastFmBackupInterval, () {
      unawaited(_onBackupTick(epoch));
    });
  }

  Future<void> _onBackupTick(int epoch) async {
    if (!ref.mounted || epoch != _epoch) {
      return;
    }
    _isBackupScheduled = false;
    if (!_hasPending) {
      return;
    }
    if (ref.read(realtimeChannelControllerProvider) is! RealtimeOpen) {
      await _reread.request();
    }
    if (ref.mounted && epoch == _epoch && _isBackupWorthwhile) {
      _scheduleBackup();
    }
  }
}
