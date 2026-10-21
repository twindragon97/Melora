/// Estado vivo de la página de un álbum externo mientras se descargan sus
/// pistas (M10 v2 A.5, C2).
///
/// La página sale del proveedor y gasta cupo de búsqueda cada vez que se pide,
/// así que **no se vuelve a pedir**. En su lugar se consulta
/// `POST /catalog/track-rows/lookup` (sólo base de datos) con los `video_id`
/// de las filas del proveedor: cada fila que vuelve con valor sustituye a la
/// externa, y la pantalla recalcula resumen y reproducibles con ella.
///
/// Mismo patrón de sondeo que `PlaylistsController` (D-161): rampa y retroceso
/// compartidos, un solo tick vivo (cada programación invalida el anterior),
/// pausa en segundo plano y nada de red cuando no hay filas vivas.
///
/// Las filas que el servidor ya casó al servir la página (en el catálogo, sin
/// audio) traen `video_id` desde S1b y también se sondean: su descarga se pide
/// por el camino del catálogo (`POST /me/downloads`), que avisa por
/// [catalogDownloadRequestedProvider]. Una fila sin `video_id` no se sondea.
library;

import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/catalog_responses.dart' show TrackListItemResponse;
import '../data/api/external_page_repository.dart';
import '../domain/track.dart' show Availability;
import '../domain/track_list.dart';
import '../data/api/active_bulk.dart' show ActiveBulk;
import 'external_album_bulk.dart';
import 'external_album_overlay.dart';
import 'external_download_controller.dart';
import 'server_catalog_controller.dart'
    show
        albumPollSchedulerProvider,
        kAlbumPollInterval,
        kLivePollInterval,
        pollBackoffDelay,
        pollRampUpDelay,
        trackListItemFromResponse;
import 'session_controller.dart';

/// Pulsos seguidos sin ver aparecer la pista pedida antes de rendirse: una
/// descarga que nunca llega a materializarse no puede sondear para siempre.
///
/// Con un lote activo el sondeo va cada [kLivePollInterval] (2 s) y no por la
/// rampa 2/4/8/10 s, así que el tope pasó de 40 a 150 pulsos para conservar
/// el mismo margen de tiempo (unos 5 min) en un álbum largo.
const int maxPollsWaitingForMaterialization = 150;

/// Consultas fallidas tras acabar un lote antes de rendirse y dejar de
/// reintentar: la superposición se queda como está en vez de sondear sin fin.
const int maxLeftoverLookupFailures = 5;

/// Una descarga por el camino del catálogo aceptada por el servidor. El número
/// distingue dos peticiones seguidas de la misma pista.
typedef CatalogDownloadRequest = ({int sequence, String trackId});

class CatalogDownloadRequested extends Notifier<CatalogDownloadRequest?> {
  @override
  CatalogDownloadRequest? build() => null;

  void report(String trackId) {
    state = (sequence: (state?.sequence ?? 0) + 1, trackId: trackId);
  }
}

final NotifierProvider<CatalogDownloadRequested, CatalogDownloadRequest?>
catalogDownloadRequestedProvider =
    NotifierProvider<CatalogDownloadRequested, CatalogDownloadRequest?>(
      CatalogDownloadRequested.new,
    );

/// Filas del catálogo halladas por `video_id`. Vacío hasta el primer pulso.
class ExternalAlbumLiveRows
    extends Notifier<Map<String, TrackListItemResponse>> {
  ExternalAlbumLiveRows(this.browseId);

  final String browseId;

  List<String> _videoIds = const <String>[];

  /// `track_id`s de las filas del catálogo de la página que traen `video_id`.
  Set<String> _catalogTrackIds = const <String>{};

  /// Filas del catálogo que la página trajo ya en curso: cuentan como vivas
  /// hasta que el sondeo las sustituye por su estado real, así un primer
  /// fallo no deja el sondeo parado.
  Set<String> _liveCatalogVideoIds = const <String>{};

  /// Lote que la página trajo activo (M14 C4b): hasta que el sondeo del lote lo
  /// sustituye, cuenta como vivo para seguir buscando las pistas que materializa.
  bool _pageBulkIsActive = false;

  /// Sube al salir de la pantalla o cambiar de sesión: una respuesta en vuelo
  /// de antes ya no es de quien mira.
  int _sessionGeneration = 0;

  /// Invalida el tick que esperaba; cada programación sube éste y deja uno.
  int _tickGeneration = 0;

  int _rampUpIndex = 0;
  int _consecutiveErrors = 0;
  int _pollsWaiting = 0;
  bool _isPaused = false;
  bool _isLookupInFlight = false;
  bool _isLookupQueued = false;

  /// El lote acabó y aún no ha llegado una consulta de filas lanzada después:
  /// hasta entonces la superposición de la página tapa el hueco entre "el lote
  /// terminó" y "la pista ya está en el catálogo".
  bool _isAwaitingLookupAfterBatchEnd = false;
  int _leftoverLookupFailures = 0;

  /// El arranque al abrir la página ocurre una vez: después mandan las
  /// escuchas y la programación del propio sondeo.
  bool _hasStartedPolling = false;

  @override
  Map<String, TrackListItemResponse> build() {
    ref.onDispose(() {
      _sessionGeneration++;
      _tickGeneration++;
    });
    ref.listen<String?>(
      sessionControllerProvider.select((SessionState s) => s.user?.id),
      (String? previous, String? next) {
        _sessionGeneration++;
        _tickGeneration++;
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
        _pollsWaiting = 0;
        _rampUpIndex = 0;
        unawaited(_lookup());
      }
    });
    ref.listen<ActiveBulk?>(externalAlbumBulkProvider(browseId), (
      ActiveBulk? previous,
      ActiveBulk? next,
    ) {
      // Un lote nuevo materializa pistas y uno que acaba merece una última
      // consulta: se reinicia la rampa solo cuando cambia el lote o su vigencia.
      final bool changed =
          previous?.id != next?.id ||
          (previous?.state.isActive ?? false) != (next?.state.isActive ?? false);
      // Sin lote anterior en el provider, el vigente es el que trajo la página.
      if ((previous?.state.isActive ?? _pageBulkIsActive) &&
          !(next?.state.isActive ?? false)) {
        _isAwaitingLookupAfterBatchEnd = true;
        _leftoverLookupFailures = 0;
        if (next == null) {
          unawaited(_lookup());
        }
      }
      if (next != null && changed) {
        _pollsWaiting = 0;
        _rampUpIndex = 0;
        unawaited(_lookup());
      }
    });
    ref.listen<CatalogDownloadRequest?>(catalogDownloadRequestedProvider, (
      CatalogDownloadRequest? previous,
      CatalogDownloadRequest? next,
    ) {
      if (next != null && _isCatalogDownload(next.trackId)) {
        _pollsWaiting = 0;
        _rampUpIndex = 0;
        unawaited(_lookup());
      }
    });
    return const <String, TrackListItemResponse>{};
  }

  /// Las filas de la página abierta que se sondean: [providerVideoIds] (filas
  /// del proveedor) y [catalogRows] (`video_id` -> `track_id` de las filas ya
  /// en el catálogo). [liveCatalogVideoIds] son las de éstas que llegan ya en
  /// curso de adquisición: entonces (o si hay una descarga pedida sin
  /// terminar) se consulta una vez y se arranca el sondeo, porque al reabrir la
  /// página a mitad de una descarga nada más lo pondría en marcha.
  ///
  /// Aquí no hay `onlyWhenIdle` como en la lista de reproducción: allí evita
  /// pisar escrituras optimistas pendientes, y esta página no escribe filas
  /// de forma optimista.
  void watch(
    List<String> providerVideoIds, {
    Map<String, String> catalogRows = const <String, String>{},
    Set<String> liveCatalogVideoIds = const <String>{},
    bool pageBulkIsActive = false,
  }) {
    _videoIds = List<String>.unmodifiable(<String>[
      ...providerVideoIds,
      ...catalogRows.keys,
    ]);
    _catalogTrackIds = Set<String>.unmodifiable(catalogRows.values);
    _liveCatalogVideoIds = liveCatalogVideoIds;
    _pageBulkIsActive = pageBulkIsActive;
    if (_hasStartedPolling || _isPaused) {
      return;
    }
    if (liveCatalogVideoIds.isNotEmpty ||
        pageBulkIsActive ||
        _hasRequestedDownloadInProgress()) {
      _hasStartedPolling = true;
      _pollsWaiting = 0;
      _rampUpIndex = 0;
      unawaited(_lookup());
    }
  }

  /// Una descarga pedida desde este cliente cuya fila aún no está terminada.
  bool _hasRequestedDownloadInProgress() {
    final Map<String, Availability> requested = ref
        .read(externalDownloadControllerProvider)
        .availabilityByVideoId;
    return _videoIds.any((String id) {
      final Availability? availability = requested[id];
      return availability == Availability.matching ||
          availability == Availability.queued ||
          availability == Availability.downloading;
    });
  }

  /// Una fila del catálogo de la página, ya fuese del catálogo al cargar o
  /// hallada después por el sondeo.
  bool _isCatalogDownload(String trackId) =>
      _catalogTrackIds.contains(trackId) ||
      state.values.any((TrackListItemResponse row) => row.track.id == trackId);

  void pause() {
    _isPaused = true;
    _tickGeneration++;
  }

  /// Al volver a primer plano lo visible es viejo: se pregunta ya, y la
  /// respuesta decide si hace falta otro pulso.
  void resume() {
    if (!_isPaused) {
      return;
    }
    _isPaused = false;
    if (_isLive()) {
      unawaited(_lookup());
    }
  }

  /// Una consulta de las filas a petición del almacén de descargas (foto del
  /// canal, M19 C7d): `track-rows/lookup` sólo toca la base de datos. No
  /// cambia el ritmo del sondeo propio.
  void reread() => unawaited(_lookup());

  bool get _hasActiveBulk =>
      ref.read(externalAlbumBulkProvider(browseId))?.state.isActive ??
      _pageBulkIsActive;

  /// Hay algo que esperar: una fila en marcha, o una descarga pedida cuya
  /// pista todavía no apareció en el catálogo.
  bool _isLive() {
    final ExternalDownloadState requested = ref.read(
      externalDownloadControllerProvider,
    );
    final bool isWaitingForMaterialization =
        _pollsWaiting < maxPollsWaitingForMaterialization &&
        _videoIds.any(
          (String id) =>
              requested.availabilityByVideoId.containsKey(id) &&
              !state.containsKey(id),
        );
    return isWaitingForMaterialization ||
        (_isAwaitingLookupAfterBatchEnd &&
            _leftoverLookupFailures < maxLeftoverLookupFailures) ||
        (_hasActiveBulk && _pollsWaiting < maxPollsWaitingForMaterialization) ||
        (_pollsWaiting < maxPollsWaitingForMaterialization &&
            ref
                .read(externalAlbumOverlayProvider(browseId).notifier)
                .hasLiveRows) ||
        (_pollsWaiting < maxPollsWaitingForMaterialization &&
            _liveCatalogVideoIds.any((String id) => !state.containsKey(id))) ||
        hasLiveAcquisitionRows(<TrackListItem>[
          for (final TrackListItemResponse row in state.values)
            trackListItemFromResponse(row),
        ]);
  }

  Future<void> _lookup() async {
    final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
    if (baseUrl == null || _videoIds.isEmpty || _isPaused) {
      return;
    }
    if (_isLookupInFlight) {
      _isLookupQueued = true;
      return;
    }
    _isLookupInFlight = true;
    final bool coversBatchEnd = _isAwaitingLookupAfterBatchEnd;
    final int generation = _sessionGeneration;
    final ExternalPageResult<Map<String, TrackListItemResponse?>> result;
    try {
      result = await ref
          .read(externalPageRepositoryProvider)
          .lookupTrackRows(baseUrl: baseUrl, videoIds: _videoIds);
    } on Object catch (error, stackTrace) {
      // El repositorio ya traduce los fallos esperados a ExternalPageFailure:
      // lo que llega aquí es un defecto, y se informa en vez de tragarlo.
      FlutterError.reportError(
        FlutterErrorDetails(
          exception: error,
          stack: stackTrace,
          library: 'external_album_live_rows',
          context: ErrorDescription('while polling an external album'),
        ),
      );
      // Una consulta que lanza no puede dejar el cerrojo puesto: la siguiente
      // tiene que poder correr, con el mismo retroceso que un fallo normal.
      if (ref.mounted && generation == _sessionGeneration) {
        _isLookupInFlight = false;
        _consecutiveErrors++;
        if (coversBatchEnd) {
          _leftoverLookupFailures++;
        }
        _scheduleNext(afterError: true);
      }
      return;
    }
    if (!ref.mounted || generation != _sessionGeneration) {
      return;
    }
    _isLookupInFlight = false;
    switch (result) {
      case ExternalPageSuccess(:final page):
        state = <String, TrackListItemResponse>{
          ...state,
          for (final MapEntry<String, TrackListItemResponse?> entry
              in page.entries)
            if (entry.value case final TrackListItemResponse row)
              entry.key: row,
        };
        _consecutiveErrors = 0;
        _pollsWaiting++;
        if (coversBatchEnd && !_hasActiveBulk) {
          _isAwaitingLookupAfterBatchEnd = false;
          ref
              .read(externalAlbumOverlayProvider(browseId).notifier)
              .noteLookupAfterBatchEnd();
        }
        _scheduleNext(afterError: false);
      case ExternalPageFailure():
        _consecutiveErrors++;
        if (coversBatchEnd) {
          _leftoverLookupFailures++;
        }
        _scheduleNext(afterError: true);
    }
    if (_isLookupQueued) {
      _isLookupQueued = false;
      unawaited(_lookup());
    }
  }

  void _scheduleNext({required bool afterError}) {
    if (_isPaused || !_isLive()) {
      return;
    }
    // Con un lote en marcha, el espaciado de las demás listas (D-222): 2 s sólo
    // mientras alguna fila se hace de verdad; con todo en cola, el lento.
    final bool isBatchLive =
        _hasActiveBulk ||
        ref.read(externalAlbumOverlayProvider(browseId).notifier).hasLiveRows;
    final bool isRunning =
        ref.read(externalAlbumOverlayProvider(browseId).notifier).hasRunningRows ||
        hasRunningAcquisitionRows(<TrackListItem>[
          for (final TrackListItemResponse row in state.values)
            trackListItemFromResponse(row),
        ]);
    final Duration delay = afterError
        ? pollBackoffDelay(_consecutiveErrors)
        : isBatchLive
        ? (isRunning ? kLivePollInterval : kAlbumPollInterval)
        : pollRampUpDelay(_rampUpIndex++);
    _tickGeneration++;
    final int tickGeneration = _tickGeneration;
    ref.read(albumPollSchedulerProvider)(delay, () {
      if (!ref.mounted || tickGeneration != _tickGeneration || _isPaused) {
        return;
      }
      unawaited(_lookup());
    });
  }
}

final externalAlbumLiveRowsProvider = NotifierProvider.autoDispose
    .family<ExternalAlbumLiveRows, Map<String, TrackListItemResponse>, String>(
      ExternalAlbumLiveRows.new,
    );
