/// Llegada de carátulas por el canal de eventos (m27-artwork §1.10, §3.6, C7).
///
/// - `artwork.changed` se fusiona en el [ArtworkStore] (que no retrocede).
/// - Al (re)abrir el canal (cada `hello`, R-M4) se relee en lote, por la
///   renovación de C2b, las `pending` del almacén; esa llamada también vuelve
///   a anotar el interés en el servidor, que lo pierde al reiniciarse. Un
///   `429` espera `Retry-After` y se reintenta **una** vez: no hay bucle.
/// - No hay sondeo por carátula en ningún sitio.
///
/// **Sin canal** (cerrado, o un usuario sin permiso de descargas, §1.10) este
/// provider no hace nada, y no hace falta: el *fetch-through* lo hace cada
/// portada en `_ServerCoverState` (`ui/artwork_image.dart`), que pide los
/// bytes aunque esté `pending` (hasta 3 intentos, esperando `Retry-After`) y,
/// con el canal abierto, una sola vez a los 5 s. `ArtworkLoader` (C3) solo
/// sirve la petición y retiene la respuesta mientras dure `Retry-After`.
///
/// Es perezoso, como `downloadSyncStoreProvider`: algo debe observarlo para
/// que escuche (lo cablean las pantallas, CW1-CW3).
library;

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/artwork_tickets.dart';
import '../data/api/realtime_channel.dart';
import '../data/api/realtime_events.dart';
import 'artwork_store.dart';
import 'artwork_tickets_provider.dart';
import 'realtime_channel_controller.dart';
import 'session_controller.dart';
import 'session_ending.dart';

/// Tope de ids de la relectura al reconectar (§3.6).
const int kArtworkRereadLimit = 200;

/// Espera si el `429` no trae `Retry-After` (§3.6).
const Duration kArtworkRereadDefaultWait = Duration(seconds: 10);

/// Tope de la espera: un `Retry-After` enorme no deja la relectura colgada.
const Duration kArtworkRereadMaxWait = Duration(seconds: 60);

final NotifierProvider<ArtworkRealtimeSync, void> artworkRealtimeSyncProvider =
    NotifierProvider<ArtworkRealtimeSync, void>(ArtworkRealtimeSync.new);

class ArtworkRealtimeSync extends Notifier<void> {
  StreamSubscription<RealtimeEvent>? _subscription;
  RealtimeCancel? _cancelWait;

  /// Se incrementa en cada `hello`: una relectura de una conexión anterior
  /// no sigue tras una nueva.
  int _generation = 0;

  @override
  void build() {
    ref.onDispose(() {
      unawaited(_subscription?.cancel());
      _subscription = null;
      _cancelWait?.call();
      _cancelWait = null;
    });

    final String? userId = ref.watch(
      sessionControllerProvider.select((SessionState s) => s.user?.id),
    );
    if (userId == null) return;
    // CF14: con el cierre en curso `user.id` sigue siendo el del usuario que
    // sale; no se suscribe a su canal.
    if (ref.watch(sessionEndingProvider)) return;
    // Igual que `DownloadSyncStore`: leer el estado reconstruye el canal
    // antes de pedir `events`.
    ref.read(realtimeChannelControllerProvider);
    // H3-a: la época del almacén al suscribirse; un evento tardío tras un
    // cierre de sesión (almacén reconstruido) no se fusiona.
    final int subscribedEpoch = ref.read(artworkStoreProvider.notifier).epoch;
    _subscription = ref
        .read(realtimeChannelControllerProvider.notifier)
        .events
        .listen((RealtimeEvent event) => _onEvent(event, subscribedEpoch));
  }

  void _onEvent(RealtimeEvent event, int subscribedEpoch) {
    switch (event) {
      case ArtworkChangedEvent():
        ref
            .read(artworkStoreProvider.notifier)
            .mergeAllIfEpoch(subscribedEpoch, event.items);
      case RealtimeHello():
        _generation++;
        _cancelWait?.call();
        _cancelWait = null;
        unawaited(_reread(_generation, isRetry: false));
      case DownloadsSnapshotEvent():
      case DownloadsChangedEvent():
      case DownloadProgressEvent():
      case AdminDownloadsQueueChangedEvent():
      case AdminDownloadsAccountChangedEvent():
      case AdminDownloadProgressEvent():
      case PlaylistImportChangedEvent():
      case AccountLinkChangedEvent():
      case LastFmScrobblingChangedEvent():
      case LovedSyncChangedEvent():
      case PersonalizationStatusChangedEvent():
      case PersonalizationInvalidatedEvent():
      case AccountStatusChangedEvent():
      case AccountPermissionsChangedEvent():
      case SessionRevokedEvent():
      case ReauthorizeRequiredEvent():
      case StreamClosingEvent():
        break;
    }
  }

  Future<void> _reread(int generation, {required bool isRetry}) async {
    final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
    final List<String> ids = ref
        .read(artworkStoreProvider.notifier)
        .pendingIds(kArtworkRereadLimit);
    if (baseUrl == null || ids.isEmpty) return;

    final ArtworkRenewalResult result = await ref
        .read(artworkTicketsRepositoryProvider)
        .renew(baseUrl: baseUrl, artworkIds: ids);
    if (!ref.mounted || generation != _generation) return;
    if (isRetry ||
        result is! ArtworkRenewalFailure ||
        result.code != ArtworkRenewalErrorCode.rateLimited) {
      return;
    }

    final Duration requested = result.retryAfter ?? kArtworkRereadDefaultWait;
    final Duration wait = requested > kArtworkRereadMaxWait
        ? kArtworkRereadMaxWait
        : requested;
    _cancelWait = ref.read(realtimeSchedulerProvider)(wait, () {
      _cancelWait = null;
      if (ref.mounted && generation == _generation) {
        unawaited(_reread(generation, isRetry: true));
      }
    });
  }
}
