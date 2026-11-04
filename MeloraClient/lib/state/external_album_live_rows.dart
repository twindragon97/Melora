/// Filas del catálogo de la página de un álbum externo (M10 v2 A.5, C2).
///
/// La página sale del proveedor y gasta cupo de búsqueda cada vez que se pide,
/// así que **no se vuelve a pedir**. En su lugar se consulta
/// `POST /catalog/track-rows/lookup` (sólo base de datos) con los `video_id`
/// de las filas del proveedor: cada fila que vuelve con valor sustituye a la
/// externa, y la pantalla recalcula resumen y reproducibles con ella.
///
/// No hay sondeo propio (M19 C8): la página es proveedor, relectura por
/// `lookup` en cada foto del canal ([reread], C7d) y el estado de descarga que
/// el almacén superpone. Aparte de eso, la consulta sólo se lanza por un hecho:
/// una descarga pedida, un lote nuevo o terminado, o volver a primer plano.
///
/// Las filas que el servidor ya casó al servir la página (en el catálogo, sin
/// audio) traen `video_id` desde S1b y también se consultan: su descarga se pide
/// por el camino del catálogo (`POST /me/downloads`), que avisa por
/// [catalogDownloadRequestedProvider]. Una fila sin `video_id` no se consulta.
library;

import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/catalog_responses.dart' show TrackListItemResponse;
import '../data/api/downloads_responses.dart' show RequestDownloadResponse;
import '../data/api/external_page_repository.dart';
import '../data/api/response_artworks.dart' show artworksOfTrackRow;
import '../data/api/active_bulk.dart' show ActiveBulk;
import '../domain/server_artwork.dart';
import 'external_album_bulk.dart';
import 'external_download_controller.dart';
import 'artwork_store.dart';
import 'session_controller.dart';

/// Una descarga por el camino del catálogo aceptada por el servidor, o una
/// cancelación confirmada. El número distingue dos avisos seguidos de la misma
/// pista. [response] es lo que contestó el servidor al pedirla (para pintar la
/// fila al momento); [wasCancelled] marca que fue una cancelación.
typedef CatalogDownloadRequest = ({
  int sequence,
  String trackId,
  RequestDownloadResponse? response,
  bool wasCancelled,
});

class CatalogDownloadRequested extends Notifier<CatalogDownloadRequest?> {
  @override
  CatalogDownloadRequest? build() => null;

  void report(String trackId, {RequestDownloadResponse? response}) {
    state = (
      sequence: (state?.sequence ?? 0) + 1,
      trackId: trackId,
      response: response,
      wasCancelled: false,
    );
  }

  void reportCancelled(String trackId) {
    state = (
      sequence: (state?.sequence ?? 0) + 1,
      trackId: trackId,
      response: null,
      wasCancelled: true,
    );
  }
}

final NotifierProvider<CatalogDownloadRequested, CatalogDownloadRequest?>
catalogDownloadRequestedProvider =
    NotifierProvider<CatalogDownloadRequested, CatalogDownloadRequest?>(
      CatalogDownloadRequested.new,
    );

/// Filas del catálogo halladas por `video_id`. Vacío hasta la primera consulta.
class ExternalAlbumLiveRows
    extends Notifier<Map<String, TrackListItemResponse>> {
  ExternalAlbumLiveRows(this.browseId);

  final String browseId;

  List<String> _videoIds = const <String>[];

  /// `track_id`s de las filas del catálogo de la página que traen `video_id`.
  Set<String> _catalogTrackIds = const <String>{};

  /// Sube al salir de la pantalla o cambiar de sesión: una respuesta en vuelo
  /// de antes ya no es de quien mira.
  int _sessionGeneration = 0;

  bool _isPaused = false;

  /// Consultas pedidas hasta ahora (también las que no salieron por estar en
  /// pausa o encoladas) y número de la última cuya respuesta ya está en el
  /// estado. Una pantalla compara ambos para saber si una respuesta es anterior
  /// a una acción suya.
  int lookupsRequested = 0;
  int lastLandedLookup = 0;

  bool _isLookupInFlight = false;
  bool _isLookupQueued = false;

  @override
  Map<String, TrackListItemResponse> build() {
    ref.onDispose(() {
      _sessionGeneration++;
    });
    ref.listen<String?>(
      sessionControllerProvider.select((SessionState s) => s.user?.id),
      (String? previous, String? next) {
        _sessionGeneration++;
        _isLookupInFlight = false;
        _isLookupQueued = false;
        state = const <String, TrackListItemResponse>{};
      },
    );
    ref.listen<ExternalDownloadState>(externalDownloadControllerProvider, (
      ExternalDownloadState? previous,
      ExternalDownloadState next,
    ) {
      final bool hasNewRequest = _videoIds.any(
        (String id) =>
            next.availabilityByVideoId.containsKey(id) &&
            !(previous?.availabilityByVideoId.containsKey(id) ?? false),
      );
      if (hasNewRequest) {
        unawaited(_lookup());
      }
    });
    ref.listen<ActiveBulk?>(externalAlbumBulkProvider(browseId), (
      ActiveBulk? previous,
      ActiveBulk? next,
    ) {
      // Un lote nuevo materializa pistas y uno que acaba merece una última
      // consulta: sólo cuando cambia el lote o su vigencia.
      final bool changed =
          previous?.id != next?.id ||
          (previous?.state.isActive ?? false) !=
              (next?.state.isActive ?? false);
      if (next != null && changed) {
        unawaited(_lookup());
      }
    });
    // Una descarga terminada: la fila externa pasa a ser la del catálogo, con
    // su audio. Sin esta consulta la fila se pintaba reproducible por el
    // estado de descarga pero sin `assetId`, y tocarla no pedía audio (§42).
    ref.listen<int>(externalDownloadCompletionsProvider, (
      int? previous,
      int next,
    ) {
      unawaited(_lookup());
    });
    ref.listen<CatalogDownloadRequest?>(catalogDownloadRequestedProvider, (
      CatalogDownloadRequest? previous,
      CatalogDownloadRequest? next,
    ) {
      if (next != null && _isCatalogDownload(next.trackId)) {
        unawaited(_lookup());
      }
    });
    return const <String, TrackListItemResponse>{};
  }

  /// Las filas de la página abierta que se consultan: [providerVideoIds] (filas
  /// del proveedor) y [catalogRows] (`video_id` -> `track_id` de las filas ya
  /// en el catálogo).
  void watch(
    List<String> providerVideoIds, {
    Map<String, String> catalogRows = const <String, String>{},
  }) {
    _videoIds = List<String>.unmodifiable(<String>[
      ...providerVideoIds,
      ...catalogRows.keys,
    ]);
    _catalogTrackIds = Set<String>.unmodifiable(catalogRows.values);
  }

  /// Una fila del catálogo de la página, ya fuese del catálogo al cargar o
  /// hallada después por la consulta.
  bool _isCatalogDownload(String trackId) =>
      _catalogTrackIds.contains(trackId) ||
      state.values.any((TrackListItemResponse row) => row.track.id == trackId);

  /// Si [trackId] es una fila que este almacén consulta (y por tanto una acción
  /// sobre ella provoca una consulta suya).
  bool watchesTrack(String trackId) => _isCatalogDownload(trackId);

  void pause() {
    _isPaused = true;
  }

  /// Al volver a primer plano lo visible es viejo: se pregunta ya.
  void resume() {
    if (!_isPaused) {
      return;
    }
    _isPaused = false;
    unawaited(_lookup());
  }

  /// Una consulta de las filas a petición del almacén de descargas (foto del
  /// canal, M19 C7d): `track-rows/lookup` sólo toca la base de datos.
  void reread() => unawaited(_lookup());

  Future<void> _lookup() async {
    final int request = ++lookupsRequested;
    final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
    if (baseUrl == null || _videoIds.isEmpty || _isPaused) {
      return;
    }
    if (_isLookupInFlight) {
      _isLookupQueued = true;
      return;
    }
    _isLookupInFlight = true;
    final int generation = _sessionGeneration;
    // `watch` puede cambiar la lista mientras la consulta vuela: sólo se
    // reemplazan las claves que de verdad se enviaron.
    final List<String> queriedVideoIds = _videoIds;
    final ExternalPageResult<Map<String, TrackListItemResponse?>> result;
    try {
      result = await ref
          .read(externalPageRepositoryProvider)
          .lookupTrackRows(baseUrl: baseUrl, videoIds: queriedVideoIds);
    } on Object catch (error, stackTrace) {
      // El repositorio ya traduce los fallos esperados a ExternalPageFailure:
      // lo que llega aquí es un defecto, y se informa en vez de tragarlo.
      FlutterError.reportError(
        FlutterErrorDetails(
          exception: error,
          stack: stackTrace,
          library: 'external_album_live_rows',
          context: ErrorDescription('while looking up an external album'),
        ),
      );
      // Una consulta que lanza no puede dejar el cerrojo puesto: la siguiente
      // tiene que poder correr.
      if (ref.mounted && generation == _sessionGeneration) {
        _isLookupInFlight = false;
        _drainQueuedLookup();
      }
      return;
    }
    if (!ref.mounted || generation != _sessionGeneration) {
      return;
    }
    _isLookupInFlight = false;
    switch (result) {
      case ExternalPageSuccess(:final page):
        ref.read(artworkStoreProvider.notifier).mergeAll(<ServerArtwork>[
          for (final TrackListItemResponse? row in page.values)
            if (row != null) ...artworksOfTrackRow(row),
        ]);
        // Una clave consultada que vuelve null o no viene (la pista ya no
        // está en el pool) pierde su fila; las no consultadas se conservan.
        lastLandedLookup = request;
        state = <String, TrackListItemResponse>{
          for (final MapEntry<String, TrackListItemResponse> entry
              in state.entries)
            if (!queriedVideoIds.contains(entry.key)) entry.key: entry.value,
          for (final MapEntry<String, TrackListItemResponse?> entry
              in page.entries)
            if (queriedVideoIds.contains(entry.key))
              if (entry.value case final TrackListItemResponse row)
                entry.key: row,
        };
      case ExternalPageFailure():
        // Sin reintento propio: la próxima foto del canal o acción vuelve a
        // consultar, y el almacén sigue mandando mientras tanto.
        break;
    }
    _drainQueuedLookup();
  }

  /// Lanza la consulta pedida mientras otra volaba. Se llama también tras una
  /// excepción; no hay bucle porque la cola sólo la llena una petición externa.
  void _drainQueuedLookup() {
    if (_isLookupQueued) {
      _isLookupQueued = false;
      unawaited(_lookup());
    }
  }
}

final externalAlbumLiveRowsProvider = NotifierProvider.autoDispose
    .family<ExternalAlbumLiveRows, Map<String, TrackListItemResponse>, String>(
      ExternalAlbumLiveRows.new,
    );
