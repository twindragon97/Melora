/// Controlador del catálogo **del servidor** (M6 §6, §7 paso 7): la entrada
/// Catálogo → artista → álbum, la primera pantalla que pinta datos reales
/// (`docs/specifications/m6-catalog.md`).
///
/// **Deliberadamente separado** de `catalog_controller.dart` (el mock de
/// M0). D-100 mantiene el camino simulado vivo hasta que cada pantalla
/// tenga su propio milestone, y un único controlador con dos fuentes --
/// "real si vengo de Catálogo, mock si vengo de Inicio" -- es exactamente
/// la clase de rama que en M5 acabó enseñando datos de la sesión
/// equivocada. Dos controladores, cada uno con una sola fuente, hacen ese
/// error imposible de escribir por accidente.
///
/// Riverpod 3: `Notifier` + `NotifierProvider`, `Ref` no genérico.
library;

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/bulk_downloads_repository.dart'
    show BulkSource, BulkSourceKind;
import '../data/api/catalog_repository.dart';
import '../data/api/catalog_responses.dart';
import '../data/api/search_responses.dart' show ExternalArtistOnServer;
import '../data/api/catalog_result.dart';
import '../data/api/downloads_responses.dart';
import '../domain/album.dart';
import '../domain/artist.dart';
import '../domain/artwork.dart';
import '../domain/session.dart';
import '../domain/track.dart';
import '../domain/track_list.dart';
import '../domain/user_state.dart';
import '../domain/user.dart';
import 'library_saves_controller.dart';
import 'session_controller.dart';

/// Estado de un detalle (artista o álbum): no existe un `empty` propio --
/// un `200` siempre trae el recurso pedido; su ausencia es `404`, que cae
/// en `error`.
enum CatalogDetailStatus { idle, loading, loaded, error }

Artist _artistFromDetail(ArtistDetailResponse response) {
  return Artist(
    id: response.id,
    name: response.name,
    artworkId: response.id,
    albumIds: response.albums
        .map((AlbumSummaryResponse album) => album.id)
        .toList(growable: false),
    topTrackIds: const <String>[],
    similarArtistIds: const <String>[],
    monthlyListeners: null,
  );
}

/// `AlbumKind` de M0 solo distingue `album`/`single`/`ep` -- no se reescribe
/// el modelo aquí (m6-catalog.md §6.5) --, así que `release_type` del
/// servidor se recorta a esos tres. `compilation` (la semilla de M6 incluye
/// uno a propósito, §5.3) y cualquier valor no reconocido caen en `album`,
/// el más genérico de los tres: nunca un valor más específico que el
/// servidor no confirmó.
AlbumKind _albumKindFromReleaseType(String releaseType) {
  switch (releaseType) {
    case 'single':
      return AlbumKind.single;
    case 'ep':
      return AlbumKind.ep;
    default:
      return AlbumKind.album;
  }
}

/// Sin `release_date` no hay año que enseñar, y M6 no lo inventa (D-32).
///
/// `Album.year` es anulable justamente por esto: la versión anterior
/// devolvía `0` como "hueco explícito", y un cero no es un hueco en
/// pantalla -- la cabecera del álbum lo pintaba como si fuera un año.
int? _albumYearFrom(DateTime? releaseDate) => releaseDate?.year;

Album albumFromSummary(
  AlbumSummaryResponse response, {
  required String artistId,
  required String artistName,
}) {
  return Album(
    id: response.id,
    title: response.title,
    artistId: artistId,
    artistName: artistName,
    year: _albumYearFrom(response.releaseDate),
    artworkId: response.id,
    // La ficha de álbum dentro de un artista no trae `items[]` (solo
    // `GET /api/v1/albums/{id}` los trae): sin pistas que enumerar aquí, se
    // deja vacía en vez de inventar ids.
    trackIds: const <String>[],
    kind: _albumKindFromReleaseType(response.releaseType),
  );
}

Album _albumFromDetail(AlbumDetailResponse response) {
  return Album(
    id: response.id,
    title: response.title,
    artistId: response.primaryArtistId,
    artistName: response.primaryArtistName,
    year: _albumYearFrom(response.releaseDate),
    artworkId: response.id,
    trackIds: response.items
        .map((TrackListItemResponse item) => item.track.id)
        .toList(growable: false),
    kind: _albumKindFromReleaseType(response.releaseType),
  );
}

TrackArtistResponse? _primaryTrackArtist(List<TrackArtistResponse> artists) {
  for (final TrackArtistResponse artist in artists) {
    if (artist.role == 'primary') {
      return artist;
    }
  }
  return artists.isEmpty ? null : artists.first;
}

/// Traduce una fila de `AlbumDetailResponse.items` al `TrackListItem` de
/// dominio. El servidor ya resolvió la precedencia de siete estados y las
/// acciones (ADR-0011 §10.2, §10.6) -- esta función solo copia, no
/// recalcula nada de eso.
TrackListItem trackListItemFromResponse(TrackListItemResponse item) {
  final TrackResponse track = item.track;
  final TrackArtistResponse? primaryArtist = _primaryTrackArtist(track.artists);
  // D-126: la duración medida del fichero (`audio.duration_ms`) gana sobre
  // la del catálogo cuando viene -- una pista sin descargar no tiene
  // fichero del que medir, y ahí se cae a la del catálogo.
  final Duration duration = Duration(
    milliseconds: item.measuredDurationMs ?? track.durationMs,
  );

  final Track domainTrack = Track(
    id: track.id,
    title: track.title,
    artistId: primaryArtist?.artistId ?? '',
    artistName: primaryArtist?.name ?? '',
    albumId: track.album?.albumId,
    albumName: track.album?.title,
    duration: duration,
    artworkId: track.id,
    trackNumber: item.position,
    isExplicit: track.variant.explicitness == 'explicit',
    // Mitad de la clave de convergencia del servidor (M13): hace falta tal
    // cual para poder pedir una descarga de esta pista más adelante.
    variantKey: track.variantKey,
    format: null,
    assetId: item.assetId,
  );

  return TrackListItem(
    track: domainTrack,
    artwork: Artwork(id: track.id),
    availability: item.availability,
    downloadProgress: item.downloadProgress,
    playbackState: item.playbackState,
    duration: duration,
    availableActions: item.availableActions,
    // `user_state` viaja junto al objeto de catálogo, no dentro (§6.5).
    userState: TrackUserState(isLiked: item.userState.isLiked),
    acquisitionJob: item.acquisitionJob,
  );
}

TrackList _trackListFromAlbumDetail(AlbumDetailResponse response) {
  final List<TrackListItem> items = response.items
      .map(trackListItemFromResponse)
      .toList(growable: false);
  return TrackList(
    id: response.id,
    kind: TrackListKind.album,
    title: response.title,
    subtitle: null,
    artworkId: response.id,
    items: items,
    summary: TrackListDownloadSummary(
      total: response.downloadSummary.total,
      available: response.downloadSummary.available,
      downloading: response.downloadSummary.downloading,
      queued: response.downloadSummary.queued,
      needsPick: response.downloadSummary.needsPick,
      failed: response.downloadSummary.failed,
      cancelled: response.downloadSummary.cancelled,
    ),
    // Se lee del contrato (`track_list.supports_bulk_download`), no se infiere
    // de las filas.
    supportsBulkDownload: response.trackList.supportsBulkDownload,
    bulkSource: BulkSource(kind: BulkSourceKind.album, id: response.id),
    activeBulk: response.activeBulk,
  );
}

/// Estado inmutable del catálogo del servidor. Ningún campo de datos se
/// interpreta sin mirar el `status` que lo acompaña: `loading`/`loaded`/
/// `empty`/`error` son estados distintos, nunca inferidos de si un campo es
/// `null` o una lista está vacía.
class ServerCatalogState {
  const ServerCatalogState({
    required this.artistDetailStatus,
    this.artistDetailArtist,
    this.artistDetailAlbums,
    this.artistDetailCanFollow = false,
    this.artistDetailIsFollowed = false,
    this.artistDetailBrowseId,
    this.artistDetailOnServer,
    required this.artistDetailError,
    required this.albumDetailStatus,
    this.albumDetailAlbum,
    this.albumDetailTrackList,
    this.albumDetailCanSave = false,
    this.albumDetailIsSaved = false,
    required this.albumDetailError,
  });

  const ServerCatalogState.initial()
    : artistDetailStatus = CatalogDetailStatus.idle,
      artistDetailArtist = null,
      artistDetailAlbums = null,
      artistDetailCanFollow = false,
      artistDetailIsFollowed = false,
      artistDetailBrowseId = null,
      artistDetailOnServer = null,
      artistDetailError = null,
      albumDetailStatus = CatalogDetailStatus.idle,
      albumDetailAlbum = null,
      albumDetailTrackList = null,
      albumDetailCanSave = false,
      albumDetailIsSaved = false,
      albumDetailError = null;

  final CatalogDetailStatus artistDetailStatus;
  final Artist? artistDetailArtist;
  final List<Album>? artistDetailAlbums;

  /// El servidor anunció `follow_artist` (M10 C9) y lo que decía
  /// `user_state.is_followed`. La verdad en pantalla es `override ?? isFollowed`.
  final bool artistDetailCanFollow;
  final bool artistDetailIsFollowed;

  /// Canal de YouTube Music del artista cargado (M10 v2 B.1), o `null`.
  final String? artistDetailBrowseId;

  /// Lo que el servidor tiene del artista (pistas para la página de reserva).
  final ExternalArtistOnServer? artistDetailOnServer;
  final CatalogErrorCode? artistDetailError;

  final CatalogDetailStatus albumDetailStatus;
  final Album? albumDetailAlbum;
  final TrackList? albumDetailTrackList;

  /// El servidor anunció `save_album` en la página (M10 C8) y lo que decía
  /// `user_state.is_saved`. La verdad en pantalla es `override ?? isSaved`.
  final bool albumDetailCanSave;
  final bool albumDetailIsSaved;
  final CatalogErrorCode? albumDetailError;

  ServerCatalogState copyWith({
    CatalogDetailStatus? artistDetailStatus,
    Artist? artistDetailArtist,
    List<Album>? artistDetailAlbums,
    bool? artistDetailCanFollow,
    bool? artistDetailIsFollowed,
    String? artistDetailBrowseId,
    bool clearArtistDetailBrowseId = false,
    ExternalArtistOnServer? artistDetailOnServer,
    bool clearArtistDetailOnServer = false,
    CatalogErrorCode? artistDetailError,
    bool clearArtistDetailError = false,
    CatalogDetailStatus? albumDetailStatus,
    Album? albumDetailAlbum,
    TrackList? albumDetailTrackList,
    bool? albumDetailCanSave,
    bool? albumDetailIsSaved,
    CatalogErrorCode? albumDetailError,
    bool clearAlbumDetailError = false,
  }) {
    return ServerCatalogState(
      artistDetailStatus: artistDetailStatus ?? this.artistDetailStatus,
      artistDetailArtist: artistDetailArtist ?? this.artistDetailArtist,
      artistDetailAlbums: artistDetailAlbums ?? this.artistDetailAlbums,
      artistDetailCanFollow:
          artistDetailCanFollow ?? this.artistDetailCanFollow,
      artistDetailIsFollowed:
          artistDetailIsFollowed ?? this.artistDetailIsFollowed,
      artistDetailBrowseId: clearArtistDetailBrowseId
          ? null
          : (artistDetailBrowseId ?? this.artistDetailBrowseId),
      artistDetailOnServer: clearArtistDetailOnServer
          ? null
          : (artistDetailOnServer ?? this.artistDetailOnServer),
      artistDetailError: clearArtistDetailError
          ? null
          : (artistDetailError ?? this.artistDetailError),
      albumDetailStatus: albumDetailStatus ?? this.albumDetailStatus,
      albumDetailAlbum: albumDetailAlbum ?? this.albumDetailAlbum,
      albumDetailTrackList: albumDetailTrackList ?? this.albumDetailTrackList,
      albumDetailCanSave: albumDetailCanSave ?? this.albumDetailCanSave,
      albumDetailIsSaved: albumDetailIsSaved ?? this.albumDetailIsSaved,
      albumDetailError: clearAlbumDetailError
          ? null
          : (albumDetailError ?? this.albumDetailError),
    );
  }

  @override
  bool operator ==(Object other) {
    if (identical(this, other)) {
      return true;
    }
    return other is ServerCatalogState &&
        other.artistDetailStatus == artistDetailStatus &&
        other.artistDetailArtist == artistDetailArtist &&
        _nullableListEquals(other.artistDetailAlbums, artistDetailAlbums) &&
        other.artistDetailCanFollow == artistDetailCanFollow &&
        other.artistDetailIsFollowed == artistDetailIsFollowed &&
        other.artistDetailBrowseId == artistDetailBrowseId &&
        other.artistDetailOnServer == artistDetailOnServer &&
        other.artistDetailError == artistDetailError &&
        other.albumDetailStatus == albumDetailStatus &&
        other.albumDetailAlbum == albumDetailAlbum &&
        other.albumDetailTrackList == albumDetailTrackList &&
        other.albumDetailCanSave == albumDetailCanSave &&
        other.albumDetailIsSaved == albumDetailIsSaved &&
        other.albumDetailError == albumDetailError;
  }

  @override
  int get hashCode => Object.hash(
    artistDetailStatus,
    artistDetailArtist,
    artistDetailAlbums == null ? null : Object.hashAll(artistDetailAlbums!),
    artistDetailCanFollow,
    artistDetailIsFollowed,
    artistDetailBrowseId,
    artistDetailOnServer,
    artistDetailError,
    albumDetailStatus,
    albumDetailAlbum,
    albumDetailTrackList,
    albumDetailCanSave,
    albumDetailIsSaved,
    albumDetailError,
  );

  @override
  String toString() =>
      'ServerCatalogState(artistDetailStatus: $artistDetailStatus, '
      'albumDetailStatus: $albumDetailStatus)';
}

/// Intervalo de régimen (el tope) del sondeo en pantallas dependientes de
/// descarga (ADR-0009 §1). El álbum es la pantalla dependiente de descarga
/// de M6; otras listas tendrán el suyo cuando les llegue su milestone.
///
/// El camino feliz no salta directo a este intervalo -- ver
/// [kAlbumPollRampUp] -- pero sigue siendo el tope al que la rampa converge
/// y el intervalo fijo que usa el backoff de error ([_albumPollBackoffDelay]).
const Duration kAlbumPollInterval = Duration(seconds: 10);

/// Progresión de arranque del sondeo en camino feliz (sin errores),
/// calibrada con las cinco descargas de punta a punta que midió el owner
/// contra un servidor real: 4,7 s, 6,6 s, 6,9 s, 7,2 s y 8,2 s -- todas por
/// debajo de los 10 s de [kAlbumPollInterval]. Con un intervalo fijo de 10 s,
/// el sondeo nunca llegaba a preguntar ni una vez: la fila saltaba de
/// `Queued` directa a su duración final sin pasar por `Downloading`, y
/// durante esos hasta 10 s la app decía `Queued` con el fichero ya en el
/// servidor.
///
/// ADR-0009 §1 fija los 10 s como arranque "a calibrar con una instancia
/// real" (§313): esta rampa es esa calibración, no una revisión del tope,
/// que sigue siendo 10 s -- [_nextAlbumPollDelay] converge a
/// [kAlbumPollInterval] en cuanto se agota esta lista y se queda ahí, para
/// no martillear cada pocos segundos una descarga larga (p. ej. un álbum de
/// 11 minutos como "The Scarecrow").
const List<Duration> kAlbumPollRampUp = <Duration>[
  Duration(seconds: 2),
  Duration(seconds: 4),
  Duration(seconds: 8),
];

/// Espaciado fijo del sondeo mientras una lista tiene un "Download all" activo
/// o alguna fila viva (en cola, emparejando o descargando). Es un cambio
/// deliberado y acotado a M14 (D-222): una descarga dura 5-8 s y a 10 s casi
/// todas las filas saltaban de `Queued` a disponible entre dos sondeos. El
/// canal en tiempo real (SSE, hito propio) sustituirá a este sondeo rápido.
///
/// Como el sondeo solo se programa cuando hay algo vivo, este es el único
/// espaciado del camino feliz de álbum, playlist y Liked; [kAlbumPollInterval]
/// queda como base del backoff de error y de la página de álbum externo.
const Duration kLivePollInterval = Duration(seconds: 2);

/// Techo del espaciado entre sondeos tras errores consecutivos (regla de
/// higiene "ante error, no machaques" del encargo de sondeo). Sin tope, un
/// fallo persistente duplicaría el intervalo sin límite hasta minutos
/// disparatados.
const Duration kAlbumPollMaxBackoff = Duration(minutes: 2);

/// Planifica el siguiente sondeo de álbum. Mismo patrón que
/// `toast_controller.dart#ToastScheduler` y `playback_controller.dart
/// #PlaybackScheduler`: en producción es un `Timer`; en tests, un
/// planificador manual que el test dispara a voluntad, para no depender del
/// reloj real ni de esperas reales.
typedef AlbumPollScheduler =
    void Function(Duration delay, void Function() onElapsed);

void realAlbumPollScheduler(Duration delay, void Function() onElapsed) {
  Timer(delay, onElapsed);
}

final Provider<AlbumPollScheduler> albumPollSchedulerProvider =
    Provider<AlbumPollScheduler>((Ref ref) => realAlbumPollScheduler);

/// Espejo en el cliente de `SERVED_ACTIONS`
/// (`interfaces/http/track_row.py` en el servidor): las únicas acciones
/// que una escritura optimista puede prometer hoy, porque son las únicas
/// con un `POST` real detrás (`routes/downloads.py`). `trackActionsFor`
/// conoce el vocabulario completo del prototipo M0 -- `retryDownload`,
/// `reprioritise`, `like`, `play`, `addToPlaylist`... -- porque el
/// catálogo simulado (`catalog_controller.dart`, D-100) todavía necesita
/// ese vocabulario entero y no se toca aquí. Pero tras un resultado real
/// del servidor, ofrecer cualquier acción fuera de este conjunto sería un
/// botón que parece activo y no hace lo que promete -- el mismo defecto
/// que el servidor ya evita no anunciando `try_again` ni
/// `reprioritize_own`. Si el servidor empieza a servir más (M14, bulk...),
/// esta lista crece con él.
const Set<TrackAction> _servedTrackActions = <TrackAction>{
  TrackAction.download,
  TrackAction.cancelDownload,
};

/// `like` y `unlike` son una sola familia: el servidor anuncia un único
/// `'like'` para los dos sentidos y el parser lo vuelve siempre
/// `TrackAction.like`, mientras que `trackActionsFor` emite `unlike` si la fila
/// ya está likeada. `trackActionsFor` tampoco mira permisos ni si la pista es
/// externa, así que no sirve para decidir si la fila tiene la familia; lo que
/// sirve es que el servidor ya anunciara cualquiera de las dos. Si la anunció,
/// se conserva la que dé `trackActionsFor` para el estado actual.
const Set<TrackAction> _likeFamily = <TrackAction>{
  TrackAction.like,
  TrackAction.unlike,
};

/// Recorta lo que devuelve [trackActionsFor] a [_servedTrackActions] (más las
/// de [_likeFamily] si `item.availableActions` ya traía alguna): esa
/// función ya decide qué acciones *significan* algo para la fila según su
/// disponibilidad y permisos, pero no distingue una escritura real de una
/// simulada. Ese tercer filtro -- "¿existe de verdad el endpoint?" -- es
/// exactamente lo que `available_actions()` del servidor aplica con
/// `served_actions`, y toda escritura optimista (el álbum aquí, las filas de
/// playlist en `PlaylistsController`) tiene que aplicarlo también para no
/// mentir mientras el sondeo no ha vuelto a confirmar nada.
List<TrackAction> servedActionsFor(
  TrackListItem item,
  Set<Permission> permissions,
) {
  final bool announcesLike = item.availableActions.any(_likeFamily.contains);
  return trackActionsFor(item, permissions)
      .where(
        (TrackAction action) =>
            _servedTrackActions.contains(action) ||
            (announcesLike && _likeFamily.contains(action)),
      )
      .toList(growable: false);
}

/// La fila tal como la deja el POST: la foto del instante en que se pidió, no
/// progreso por byte (D-37), así que `download_progress`, `pick_ref` y
/// `failure` se borran en vez de heredarse. `TrackListItemResponse` no tiene
/// `copyWith`, de ahí la reconstrucción entera. La comparten las playlists y
/// Liked Songs.
TrackListItemResponse rowAfterDownload(
  TrackListItemResponse row,
  RequestDownloadResponse response,
  Set<Permission> permissions,
) {
  final TrackListItem current = trackListItemFromResponse(row);
  final TrackListItem provisional = TrackListItem(
    track: current.track,
    artwork: current.artwork,
    availability: response.rowAvailability,
    downloadProgress: null,
    playbackState: current.playbackState,
    duration: current.duration,
    availableActions: current.availableActions,
    userState: current.userState,
    acquisitionJob: response.hasAcquisitionJob,
  );
  return TrackListItemResponse(
    itemId: row.itemId,
    position: row.position,
    track: row.track,
    userState: row.userState,
    availability: provisional.availability,
    playbackState: row.playbackState,
    availableActions: servedActionsFor(provisional, permissions),
    acquisitionJob: provisional.acquisitionJob,
    assetId: row.assetId,
    measuredDurationMs: row.measuredDurationMs,
  );
}

/// Siguiente espaciado del camino feliz del sondeo: el escalón
/// [rampUpIndex] de [kAlbumPollRampUp], o [kAlbumPollInterval] en cuanto la
/// rampa se agota. Lo comparten el álbum y la playlist abierta.
Duration pollRampUpDelay(int rampUpIndex) {
  return rampUpIndex < kAlbumPollRampUp.length
      ? kAlbumPollRampUp[rampUpIndex]
      : kAlbumPollInterval;
}

/// Espaciado tras [consecutiveErrors] errores seguidos (regla de higiene 6):
/// dobla en cada fallo hasta [kAlbumPollMaxBackoff], en vez de insistir cada
/// [kAlbumPollInterval] contra un servidor que ya está respondiendo mal.
Duration pollBackoffDelay(int consecutiveErrors) {
  final int exponent = consecutiveErrors.clamp(1, 10);
  final Duration delay = kAlbumPollInterval * (1 << (exponent - 1));
  return delay > kAlbumPollMaxBackoff ? kAlbumPollMaxBackoff : delay;
}

class ServerCatalogController extends Notifier<ServerCatalogState> {
  /// Reloj lógico de escrituras sobre `albumDetailTrackList`: cada
  /// `loadAlbum` reserva el siguiente número antes de pedir al servidor, y
  /// `applyDownloadResult` también avanza este mismo contador al escribir
  /// de forma optimista. `_appliedAlbumLoadSequence` guarda el número de la
  /// última escritura que de verdad se aplicó. Una respuesta de `loadAlbum`
  /// cuyo número sea menor que el ya aplicado es más vieja que lo que ya
  /// se ve en pantalla y se descarta sin tocar el estado -- es la defensa
  /// contra el sondeo en vuelo *antes* de pulsar Download que vuelve
  /// *después*: sin esto, pisaría la fila optimista con un "Not on your
  /// server" calculado con datos de antes de pedir la descarga.
  int _nextAlbumLoadSequence = 0;
  int _appliedAlbumLoadSequence = 0;

  /// Sube cuando la sesión termina o cambia de usuario. `loadArtist` y
  /// `loadAlbum` la capturan antes del `await` y descartan su respuesta si
  /// cambió: desde M10 lo que traen es privado (`isSaved`, `isFollowed`, el
  /// `userState` de cada fila), y una respuesta pedida por A que llega con B
  /// ya dentro no puede pintarse. Mismo patrón que
  /// `LikedSongsController.sessionGeneration`.
  int _sessionGeneration = 0;

  String? _requestedAlbumId;

  /// Último álbum pedido a [loadAlbum], aunque su primera respuesta no haya
  /// llegado. `albumDetailAlbum` no sirve para saber qué álbum tiene abierto el
  /// usuario: durante esa primera carga sigue guardando el anterior.
  String? get requestedAlbumId => _requestedAlbumId;

  @override
  ServerCatalogState build() {
    // M6 §7 paso 7: nada de lo cargado sobrevive a un cambio de sesión. El
    // catálogo en sí no es secreto (D-03), pero desde M10 el detalle de
    // artista y de álbum lleva estado privado del usuario (guardado,
    // seguido, "me gusta" por fila): un proceso de app de larga vida donde
    // un usuario cierra sesión y otro entra no debe mostrar ni aplicar lo
    // que cargó el anterior, ni siquiera una respuesta que aún estuviera en
    // vuelo (`_sessionGeneration`). Mismo mecanismo que
    // `SessionController.onSessionEnded` limpia el suyo (borra el token,
    // vuelve a `authRequired`): aquí se limpia el propio en cuanto esa
    // transición ocurre, sin duplicar la lógica que decide *cuándo* la
    // sesión terminó.
    ref.listen<SessionState>(sessionControllerProvider, (
      SessionState? previous,
      SessionState next,
    ) {
      final bool wasAuthenticated =
          previous?.phase == ConnectionPhase.authenticated;
      final bool isAuthenticated = next.phase == ConnectionPhase.authenticated;
      final bool isOtherUser =
          isAuthenticated && previous?.user?.id != next.user?.id;
      if (wasAuthenticated && (!isAuthenticated || isOtherUser)) {
        _sessionGeneration++;
        _requestedAlbumId = null;
        state = const ServerCatalogState.initial();
      }
    });
    return const ServerCatalogState.initial();
  }

  String? _baseUrl() => ref.read(sessionControllerProvider).server?.url;

  /// `GET /api/v1/artists/{artist_id}`.
  Future<void> loadArtist(String artistId) async {
    final String? baseUrl = _baseUrl();
    if (baseUrl == null) {
      return;
    }

    state = state.copyWith(
      artistDetailStatus: CatalogDetailStatus.loading,
      clearArtistDetailError: true,
    );

    final int sessionGeneration = _sessionGeneration;
    final ServerReadTicket ticket = ref
        .read(librarySavesControllerProvider.notifier)
        .beginServerRead();
    final ArtistDetailResult result = await ref
        .read(catalogRepositoryProvider)
        .getArtist(baseUrl: baseUrl, artistId: artistId);

    if (!ref.mounted || sessionGeneration != _sessionGeneration) {
      return;
    }

    switch (result) {
      case ArtistDetailSuccess(:final response):
        // D-195: lo que el servidor dice manda sobre un override viejo.
        if (response.canFollowArtist) {
          ref
              .read(librarySavesControllerProvider.notifier)
              .adoptServerFollowedArtists(<String, bool>{
                response.id: response.isFollowed,
              }, ticket);
        }
        final String? browseId = response.youtubeMusicBrowseId;
        state = state.copyWith(
          artistDetailStatus: CatalogDetailStatus.loaded,
          artistDetailArtist: _artistFromDetail(response),
          artistDetailCanFollow: response.canFollowArtist,
          artistDetailIsFollowed: response.isFollowed,
          artistDetailBrowseId: browseId,
          clearArtistDetailBrowseId: browseId == null,
          artistDetailOnServer: response.onYourServer,
          clearArtistDetailOnServer: response.onYourServer == null,
          artistDetailAlbums: response.albums
              .map(
                (AlbumSummaryResponse album) => albumFromSummary(
                  album,
                  artistId: response.id,
                  artistName: response.name,
                ),
              )
              .toList(growable: false),
          clearArtistDetailError: true,
        );
      case ArtistDetailFailure(:final code):
        state = state.copyWith(
          artistDetailStatus: CatalogDetailStatus.error,
          artistDetailError: code,
        );
    }
  }

  /// `GET /api/v1/albums/{album_id}`.
  ///
  /// Refresco silencioso (M6-E): si el
  /// álbum que se pide ya es el que se ve en pantalla, una recarga (manual
  /// o de sondeo) no vuelve a `loading` -- repintar el esqueleto cada 10 s
  /// sería un parpadeo peor que el síntoma que el sondeo viene a arreglar.
  /// Navegar a un álbum **distinto** sí pasa por `loading`/`error` como
  /// siempre: `hasVisibleAlbum` compara el id, no solo "hay algo pintado".
  Future<void> loadAlbum(String albumId) async {
    final String? baseUrl = _baseUrl();
    if (baseUrl == null) {
      return;
    }
    _requestedAlbumId = albumId;

    final bool hasVisibleAlbum =
        state.albumDetailAlbum?.id == albumId &&
        state.albumDetailTrackList != null;
    if (!hasVisibleAlbum) {
      state = state.copyWith(
        albumDetailStatus: CatalogDetailStatus.loading,
        clearAlbumDetailError: true,
      );
    }

    final int mySequence = ++_nextAlbumLoadSequence;
    final int sessionGeneration = _sessionGeneration;
    final ServerReadTicket ticket = ref
        .read(librarySavesControllerProvider.notifier)
        .beginServerRead();
    final AlbumDetailResult result = await ref
        .read(catalogRepositoryProvider)
        .getAlbum(baseUrl: baseUrl, albumId: albumId);

    if (!ref.mounted || sessionGeneration != _sessionGeneration) {
      return;
    }

    if (mySequence < _appliedAlbumLoadSequence) {
      // Una escritura más reciente ya se aplicó mientras esta petición
      // seguía en vuelo -- otra carga que terminó antes, o una descarga
      // optimista (`applyDownloadResult`) pedida después de que esta
      // empezara. Aplicarla ahora pisaría con datos más viejos lo que ya
      // se ve en pantalla.
      return;
    }

    switch (result) {
      case AlbumDetailSuccess(:final response):
        _appliedAlbumLoadSequence = mySequence;
        // D-195: lo que el servidor dice manda sobre un override viejo, tanto
        // del álbum como del like de cada fila.
        final LibrarySavesController saves = ref.read(
          librarySavesControllerProvider.notifier,
        );
        if (response.canSaveAlbum) {
          saves.adoptServerSavedAlbums(<String, bool>{
            response.id: response.isSaved,
          }, ticket);
        }
        saves.adoptServerLiked(<String, bool>{
          for (final TrackListItemResponse item in response.items)
            item.track.id: item.userState.isLiked,
        }, ticket);
        final TrackList trackList = _trackListFromAlbumDetail(response);
        state = state.copyWith(
          albumDetailStatus: CatalogDetailStatus.loaded,
          albumDetailAlbum: _albumFromDetail(response),
          albumDetailTrackList: trackList,
          albumDetailCanSave: response.canSaveAlbum,
          albumDetailIsSaved: response.isSaved,
          clearAlbumDetailError: true,
        );
      case AlbumDetailFailure(:final code):
        // Con álbum ya visible, una relectura fallida no lo tira.
        if (!hasVisibleAlbum) {
          state = state.copyWith(
            albumDetailStatus: CatalogDetailStatus.error,
            albumDetailError: code,
          );
        }
    }
  }

  /// Pinta en la fila de [trackId] el estado que acaba de devolver
  /// `POST /me/downloads`, sin volver a pedir nada (hallazgo del owner,
  /// M13): la respuesta ya trae el estado del job, así que la fila puede
  /// reflejarlo de inmediato en vez de quedarse en `notAvailable` mientras
  /// el toast dice otra cosa.
  ///
  /// Esto **no** es progreso por byte -- `percent`/`speed_bps`/`eta_s` siguen
  /// siendo de M16 -- sino la foto del instante en que se pidió: sin el
  /// sondeo de `loadAlbum` ya retirado (M19), esta fila se habría quedado así
  /// hasta recargar la pantalla a mano si el canal no la superpusiera. Por eso
  /// `downloadProgress` se borra explícitamente en vez de reusar el de la fila
  /// anterior.
  ///
  /// **Y no se borra porque el servidor no mande progreso**, que es lo que
  /// decía antes este comentario y es falso: con `result: "joined"` el cuerpo
  /// sale de un job ya en marcha, con sus `bytes_done`/`bytes_total`, así que
  /// `percent` puede venir con un número real (`routes/downloads.py:151`). Se
  /// borra porque la regla de `D-37` es **no inventar un progreso**, y esta
  /// fila es la foto de un instante, no una medida que se vaya a refrescar
  /// byte a byte: pintar una barra aquí prometería un avance que sólo M16
  /// sostiene. La regla se aguanta sola; la premisa falsa no.
  /// (`TrackListItem.copyWith` no
  /// sirve aquí: su patrón `campo ?? this.campo` no puede expresar "borra
  /// esto", así que la fila se reconstruye entera en vez de partir de la
  /// anterior.)
  ///
  /// Si no hay álbum cargado o [trackId] no es una de sus filas, no hace
  /// nada: la pista se pudo pedir desde una pantalla que no es esta (un
  /// bulk de M14, u otro álbum que ya no está en memoria).
  void applyDownloadResult(String trackId, RequestDownloadResponse response) {
    final TrackList? list = state.albumDetailTrackList;
    if (list == null) {
      return;
    }
    final int index = list.items.indexWhere(
      (TrackListItem item) => item.track.id == trackId,
    );
    if (index == -1) {
      return;
    }

    // Marca esta escritura como la más reciente conocida (sondeo de
    // ADR-0009 §1, "cuidado con una cosa concreta" del encargo): un
    // `GET /albums/{id}` que ya estuviera en vuelo *antes* de este pulso de
    // Download se calculó con datos de antes de pedir la descarga, así que
    // si responde después no puede pisar esta fila. `loadAlbum` descarta
    // cualquier respuesta cuyo número sea anterior a
    // `_appliedAlbumLoadSequence`.
    _appliedAlbumLoadSequence = ++_nextAlbumLoadSequence;

    final Set<Permission> permissions = ref
        .read(sessionControllerProvider)
        .permissions;
    final TrackListItem current = list.items[index];
    // `alreadyInPool` manda un `TrackResponse` (campo `track`), y ese
    // objeto nunca trae `audio`: el servidor pone `asset_id` **en la fila**
    // (ADR-0011 §7.1), no dentro de `track`. El `asset_id` real de una
    // pista recién disponible llega con la relectura del álbum, que ya
    // refresca esta fila con lo que `TrackListItemResponse` sí trae.
    final TrackListItem provisional = TrackListItem(
      track: current.track,
      artwork: current.artwork,
      availability: response.rowAvailability,
      downloadProgress: null,
      playbackState: current.playbackState,
      duration: current.duration,
      availableActions: current.availableActions,
      userState: current.userState,
      acquisitionJob: response.hasAcquisitionJob,
    );
    final TrackListItem updated = provisional.copyWith(
      availableActions: servedActionsFor(provisional, permissions),
    );

    final List<TrackListItem> items = List<TrackListItem>.of(list.items);
    items[index] = updated;
    final TrackListDownloadSummary summary = _summaryAfterAvailabilityChange(
      summary: list.summary,
      from: current.availability,
      to: updated.availability,
    );
    final TrackList updatedList = list.copyWith(items: items, summary: summary);
    state = state.copyWith(albumDetailTrackList: updatedList);
  }

  /// Pinta en la fila de [trackId] el resultado de cancelar su descarga
  /// (M13, el hallazgo del owner: el toast decía "cancelado" sin que nadie
  /// llamara al servidor, y la fila se quedaba tal cual).
  ///
  /// Mismo patrón que [applyDownloadResult] -- sin volver a pedir nada --
  /// porque quien llama (`detail_scaffold.dart._cancelRealDownload`) ya solo
  /// invoca esto después de que `POST .../cancel` respondiera `200` **para
  /// un `job_id` que salió de la propia lista de descargas del usuario**
  /// (`GET /me/downloads`), que es la única confirmación de la que este
  /// cliente puede fiarse (`D-83`: el `200` de cancelar no distingue por sí
  /// solo un job propio de uno ajeno o inexistente).
  ///
  /// Sin solicitud propia activa, la fila vuelve a `notAvailable` -- no hay
  /// un estado "cancelled" en [Availability] (docstring de
  /// [TrackListDownloadSummary]), así que no hace falta más que eso. No
  /// reprograma nada: cancelar quita una fila viva, nunca añade una.
  ///
  /// Si no hay álbum cargado o [trackId] no es una de sus filas, no hace
  /// nada: la pista se pudo cancelar desde una pantalla que no es esta.
  void applyCancelResult(String trackId) {
    final TrackList? list = state.albumDetailTrackList;
    if (list == null) {
      return;
    }
    final int index = list.items.indexWhere(
      (TrackListItem item) => item.track.id == trackId,
    );
    if (index == -1) {
      return;
    }

    // Misma regla que `applyDownloadResult`: esta escritura es la más
    // reciente conocida, así que un sondeo en vuelo con datos de antes de
    // cancelar no puede pisarla al responder después.
    _appliedAlbumLoadSequence = ++_nextAlbumLoadSequence;

    final Set<Permission> permissions = ref
        .read(sessionControllerProvider)
        .permissions;
    final TrackListItem current = list.items[index];
    final TrackListItem provisional = TrackListItem(
      track: current.track,
      artwork: current.artwork,
      availability: Availability.notAvailable,
      downloadProgress: null,
      playbackState: current.playbackState,
      duration: current.duration,
      availableActions: current.availableActions,
      userState: current.userState,
    );
    final TrackListItem updated = provisional.copyWith(
      availableActions: servedActionsFor(provisional, permissions),
    );

    final List<TrackListItem> items = List<TrackListItem>.of(list.items);
    items[index] = updated;
    final TrackListDownloadSummary summary = _summaryAfterAvailabilityChange(
      summary: list.summary,
      from: current.availability,
      to: updated.availability,
    );
    final TrackList updatedList = list.copyWith(items: items, summary: summary);
    state = state.copyWith(albumDetailTrackList: updatedList);
  }
}

/// Mueve el resumen de un estado de disponibilidad a otro **sin
/// recalcularlo entero** (`TrackListDownloadSummary.from(items)` no sirve
/// aquí: fija `cancelled` a 0 y tiraría el contador real que manda el
/// servidor -- ver el docstring de esa fábrica).
///
/// Solo [Availability.available], `downloading`, `queued`, `needsPick` y
/// `failed` tienen contador propio en [TrackListDownloadSummary]; `matching`
/// y `notAvailable` no lo tienen (`notAvailable` es lo que sobra, se deriva
/// en `_StatusCard`, nunca se guarda), así que una transición hacia o desde
/// esos dos estados no mueve ningún contador -- que es justo lo que hace
/// falta para que el resto siga cuadrando con `total`.
///
/// `total` nunca cambia aquí: una pista que cambia de estado sigue siendo la
/// misma pista del álbum, no una pista nueva.
TrackListDownloadSummary _summaryAfterAvailabilityChange({
  required TrackListDownloadSummary summary,
  required Availability from,
  required Availability to,
}) {
  if (from == to) {
    return summary;
  }
  return TrackListDownloadSummary(
    total: summary.total,
    available:
        summary.available +
        _availabilityDelta(Availability.available, from, to),
    downloading:
        summary.downloading +
        _availabilityDelta(Availability.downloading, from, to),
    queued: summary.queued + _availabilityDelta(Availability.queued, from, to),
    needsPick:
        summary.needsPick +
        _availabilityDelta(Availability.needsPick, from, to),
    failed: summary.failed + _availabilityDelta(Availability.failed, from, to),
    // `cancelled` no es un `Availability`: una solicitud cancelada deja de
    // existir y la fila vuelve a `notAvailable` (docstring de la clase), así
    // que ninguna transición de disponibilidad lo toca aquí.
    cancelled: summary.cancelled,
  );
}

/// Cuánto se mueve el contador de [counter] cuando una fila pasa de [from] a
/// [to]: -1 si salía de ese contador, +1 si entra en él, 0 si no participa.
int _availabilityDelta(
  Availability counter,
  Availability from,
  Availability to,
) {
  int delta = 0;
  if (from == counter) {
    delta -= 1;
  }
  if (to == counter) {
    delta += 1;
  }
  return delta;
}

final NotifierProvider<ServerCatalogController, ServerCatalogState>
serverCatalogControllerProvider =
    NotifierProvider<ServerCatalogController, ServerCatalogState>(
      ServerCatalogController.new,
    );

bool _listEquals<T>(List<T> a, List<T> b) {
  if (a.length != b.length) {
    return false;
  }
  for (int i = 0; i < a.length; i++) {
    if (a[i] != b[i]) {
      return false;
    }
  }
  return true;
}

bool _nullableListEquals<T>(List<T>? a, List<T>? b) {
  if (a == null || b == null) {
    return a == b;
  }
  return _listEquals(a, b);
}
