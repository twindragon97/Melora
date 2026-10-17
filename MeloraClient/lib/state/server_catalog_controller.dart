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

import '../data/api/catalog_repository.dart';
import '../data/api/catalog_responses.dart';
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
import 'session_controller.dart';

/// `limit` por defecto de `GET /api/v1/artists` (M6 §4: 50 por defecto, 200
/// máximo). Repetido aquí como constante del cliente -- el servidor ya
/// aplica su propio tope si este valor cambiara -- para que cada llamada de
/// paginación pida el mismo tamaño de página sin escribirlo dos veces.
const int kCatalogDefaultPageSize = 50;

/// Estado de una lista paginada: `idle` antes de la primera carga,
/// `loading` mientras llega la primera página, `loaded` con al menos un
/// ítem, `empty` con cero ítems (`200` legítimo, no un error) y `error` si
/// la carga falló sin tener nada previo. Son estados **distintos**, no un
/// campo de datos que pueda ser `null` por más de un motivo a la vez.
enum CatalogListStatus { idle, loading, loaded, empty, error }

/// Estado de un detalle (artista o álbum): no existe un `empty` propio --
/// un `200` siempre trae el recurso pedido; su ausencia es `404`, que cae
/// en `error`.
enum CatalogDetailStatus { idle, loading, loaded, error }

/// El artista de una fila de `GET /api/v1/artists`, ya como dominio.
/// `Artist.topTrackIds`/`similarArtistIds`/`monthlyListeners` no tienen
/// productor en el catálogo del servidor (M6 §6.5, D-99): siempre
/// vacío/`null`, nunca derivados de aquí.
Artist _artistFromSummary(ArtistSummaryResponse response) {
  return Artist(
    id: response.id,
    name: response.name,
    // Sin tabla de carátulas en M6 (D-98): se usa el id propio como clave
    // estable del degradado de reserva determinista
    // (`domain/artwork.dart ArtworkFallback.derive`), igual que hace
    // `CatalogController` cuando no encuentra artwork en el mock.
    artworkId: response.id,
    albumIds: const <String>[],
    topTrackIds: const <String>[],
    similarArtistIds: const <String>[],
    monthlyListeners: null,
  );
}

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

Album _albumFromSummary(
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
    // M6 §6.3: la descarga masiva es M14, así que el descriptor del servidor
    // trae siempre `false` -- se lee del contrato, no se infiere de las
    // filas.
    supportsBulkDownload: response.trackList.supportsBulkDownload,
  );
}

/// Estado inmutable del catálogo del servidor. Ningún campo de datos se
/// interpreta sin mirar el `status` que lo acompaña: `loading`/`loaded`/
/// `empty`/`error` son estados distintos, nunca inferidos de si un campo es
/// `null` o una lista está vacía.
class ServerCatalogState {
  const ServerCatalogState({
    required this.artistListStatus,
    required this.artists,
    required this.artistListCursor,
    required this.isLoadingMoreArtists,
    required this.isRefreshingArtists,
    required this.artistListError,
    required this.artistDetailStatus,
    this.artistDetailArtist,
    this.artistDetailAlbums,
    this.artistDetailCanFollow = false,
    this.artistDetailIsFollowed = false,
    required this.artistDetailError,
    required this.albumDetailStatus,
    this.albumDetailAlbum,
    this.albumDetailTrackList,
    this.albumDetailCanSave = false,
    this.albumDetailIsSaved = false,
    required this.albumDetailError,
  });

  const ServerCatalogState.initial()
    : artistListStatus = CatalogListStatus.idle,
      artists = const <Artist>[],
      artistListCursor = null,
      isLoadingMoreArtists = false,
      isRefreshingArtists = false,
      artistListError = null,
      artistDetailStatus = CatalogDetailStatus.idle,
      artistDetailArtist = null,
      artistDetailAlbums = null,
      artistDetailCanFollow = false,
      artistDetailIsFollowed = false,
      artistDetailError = null,
      albumDetailStatus = CatalogDetailStatus.idle,
      albumDetailAlbum = null,
      albumDetailTrackList = null,
      albumDetailCanSave = false,
      albumDetailIsSaved = false,
      albumDetailError = null;

  final CatalogListStatus artistListStatus;
  final List<Artist> artists;
  final String? artistListCursor;
  final bool isLoadingMoreArtists;

  /// Hay una recarga en vuelo **con artistas ya visibles en pantalla**.
  ///
  /// Distinto de `artistListStatus == loading`, que significa "no hay nada que
  /// enseñar todavía". Existe porque mantener el contenido anterior mientras se
  /// refresca evita el parpadeo, pero **presenta como confirmado algo que aún
  /// no lo está**: con la API parada, el owner vio los cuatro artistas un par
  /// de segundos y después el error (2026-09-30). La respuesta no es volver a
  /// parpadear, es que la pantalla pueda decir que está comprobando.
  final bool isRefreshingArtists;
  final CatalogErrorCode? artistListError;

  final CatalogDetailStatus artistDetailStatus;
  final Artist? artistDetailArtist;
  final List<Album>? artistDetailAlbums;

  /// El servidor anunció `follow_artist` (M10 C9) y lo que decía
  /// `user_state.is_followed`. La verdad en pantalla es `override ?? isFollowed`.
  final bool artistDetailCanFollow;
  final bool artistDetailIsFollowed;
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
    CatalogListStatus? artistListStatus,
    List<Artist>? artists,
    String? artistListCursor,
    bool clearArtistListCursor = false,
    bool? isLoadingMoreArtists,
    bool? isRefreshingArtists,
    CatalogErrorCode? artistListError,
    bool clearArtistListError = false,
    CatalogDetailStatus? artistDetailStatus,
    Artist? artistDetailArtist,
    List<Album>? artistDetailAlbums,
    bool? artistDetailCanFollow,
    bool? artistDetailIsFollowed,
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
      artistListStatus: artistListStatus ?? this.artistListStatus,
      artists: artists ?? this.artists,
      artistListCursor: clearArtistListCursor
          ? null
          : (artistListCursor ?? this.artistListCursor),
      isLoadingMoreArtists: isLoadingMoreArtists ?? this.isLoadingMoreArtists,
      isRefreshingArtists: isRefreshingArtists ?? this.isRefreshingArtists,
      artistListError: clearArtistListError
          ? null
          : (artistListError ?? this.artistListError),
      artistDetailStatus: artistDetailStatus ?? this.artistDetailStatus,
      artistDetailArtist: artistDetailArtist ?? this.artistDetailArtist,
      artistDetailAlbums: artistDetailAlbums ?? this.artistDetailAlbums,
      artistDetailCanFollow:
          artistDetailCanFollow ?? this.artistDetailCanFollow,
      artistDetailIsFollowed:
          artistDetailIsFollowed ?? this.artistDetailIsFollowed,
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
        other.artistListStatus == artistListStatus &&
        _listEquals(other.artists, artists) &&
        other.artistListCursor == artistListCursor &&
        other.isLoadingMoreArtists == isLoadingMoreArtists &&
        other.isRefreshingArtists == isRefreshingArtists &&
        other.artistListError == artistListError &&
        other.artistDetailStatus == artistDetailStatus &&
        other.artistDetailArtist == artistDetailArtist &&
        _nullableListEquals(other.artistDetailAlbums, artistDetailAlbums) &&
        other.artistDetailCanFollow == artistDetailCanFollow &&
        other.artistDetailIsFollowed == artistDetailIsFollowed &&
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
    artistListStatus,
    Object.hashAll(artists),
    artistListCursor,
    isLoadingMoreArtists,
    isRefreshingArtists,
    artistListError,
    artistDetailStatus,
    artistDetailArtist,
    artistDetailAlbums == null ? null : Object.hashAll(artistDetailAlbums!),
    artistDetailCanFollow,
    artistDetailIsFollowed,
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
      'ServerCatalogState(artistListStatus: $artistListStatus, '
      'artists: ${artists.length}, artistDetailStatus: $artistDetailStatus, '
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

/// Recorta lo que devuelve [trackActionsFor] a [_servedTrackActions]: esa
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
  return trackActionsFor(
    item,
    permissions,
  ).where(_servedTrackActions.contains).toList(growable: false);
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
  );
  return TrackListItemResponse(
    itemId: row.itemId,
    position: row.position,
    track: row.track,
    userState: row.userState,
    availability: provisional.availability,
    playbackState: row.playbackState,
    availableActions: servedActionsFor(provisional, permissions),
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
  /// Álbum que la pantalla visible quiere ver sondeado (ADR-0009 §1), o
  /// `null` si ninguna pantalla lo ha pedido. Lo fija
  /// `setAlbumPollingTarget`, nunca `loadAlbum`: cargar un álbum y querer
  /// que se sondee son cosas distintas (una carga puede venir de un sitio
  /// que no es la pantalla de álbum, por ejemplo un bulk de M14).
  String? _polledAlbumId;

  /// Ciclo de vida de la app en primer plano/segundo plano (regla de
  /// higiene 2 del encargo): mientras sea `true`, ningún tick programado
  /// hace red, aunque su generación siga siendo la vigente.
  bool _pollingPaused = false;

  /// Token de invalidación de los temporizadores ya programados. El
  /// planificador inyectable (`AlbumPollScheduler`) no devuelve un
  /// `Timer` cancelable -- mismo contrato que `PlaybackScheduler` y
  /// `ToastScheduler` -- así que "cancelar" aquí significa "subir la
  /// generación": cualquier tick que llegue con una generación vieja se
  /// ignora en cuanto se ejecuta, sin tocar la red.
  int _pollGeneration = 0;

  /// Errores de sondeo consecutivos, para espaciar los reintentos (regla de
  /// higiene 6: "ante error, no machaques"). Se reinicia a 0 en cuanto un
  /// sondeo tiene éxito.
  int _consecutiveAlbumPollErrors = 0;

  /// Cuántos ticks del camino feliz ya se han programado para el álbum
  /// vigente, para avanzar por [kAlbumPollRampUp] y no repetir el primer
  /// escalón en cada sondeo. Es independiente de
  /// `_consecutiveAlbumPollErrors`: esto es la cadencia de "todo va bien",
  /// aquello es el backoff de "el servidor está fallando" -- dos ejes
  /// distintos que no deben mezclarse (ver docstring de
  /// [_scheduleNextAlbumPollAfterError]). Se reinicia a 0 solo cuando cambia
  /// el álbum sondeado ([setAlbumPollingTarget]): mientras sea el mismo
  /// álbum, la rampa sigue avanzando aunque de por medio haya habido un
  /// pulso de Download ([applyDownloadResult]) o un error puntual.
  int _albumPollRampUpIndex = 0;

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

  @override
  ServerCatalogState build() {
    // M6 §7 paso 7: nada de lo cargado sobrevive a un cambio de sesión. El
    // catálogo no es secreto (D-03), pero el estado sí debe vaciarse: un
    // proceso de app de larga vida donde un usuario cierra sesión y otro
    // entra no debe arrancar la pantalla de Catálogo mostrando ya lo que
    // cargó el anterior. Mismo mecanismo que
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
      if (wasAuthenticated && !isAuthenticated) {
        state = const ServerCatalogState.initial();
        // El sondeo de ADR-0009 §1 no sobrevive a la sesión que lo pidió:
        // sin esto, un tick ya programado antes de cerrar sesión seguiría
        // vivo (aunque inofensivo, porque `loadAlbum` ya no tiene
        // `baseUrl` y se para en el primer early-return).
        _polledAlbumId = null;
        _pollGeneration++;
      }
    });
    return const ServerCatalogState.initial();
  }

  String? _baseUrl() => ref.read(sessionControllerProvider).server?.url;

  /// Primera página de `GET /api/v1/artists`. Reemplaza la lista entera --
  /// para "cargar más" está [loadMoreArtists].
  Future<void> loadArtists() async {
    final String? baseUrl = _baseUrl();
    if (baseUrl == null ||
        state.artistListStatus == CatalogListStatus.loading) {
      return;
    }

    // Solo se pasa a `loading` cuando no hay nada que enseñar. Si la lista ya
    // tiene artistas, esto es un **refresco**: se vuelve a pedir sin vaciar la
    // pantalla, para que volver a entrar no parpadee con el esqueleto de carga
    // cada vez.
    //
    // Si el refresco falla, el estado **sí** pasa a `error` y los artistas de
    // antes dejan de verse. Es deliberado y distinto de `loadMoreArtists`, que
    // conserva lo cargado: allí el fallo es de *una página más*, y lo ya
    // mostrado sigue siendo válido; aquí el usuario ha pedido ver el catálogo
    // otra vez, y enseñarle en silencio una copia que no se ha podido
    // confirmar es peor que decirle que no se ha podido confirmar.
    if (state.artists.isEmpty) {
      state = state.copyWith(
        artistListStatus: CatalogListStatus.loading,
        clearArtistListError: true,
      );
    } else {
      // Se conserva lo visible **y se anuncia** que se está comprobando. Sin
      // el aviso, los artistas de antes se leen como recién confirmados.
      state = state.copyWith(isRefreshingArtists: true);
    }

    final ArtistListResult result = await ref
        .read(catalogRepositoryProvider)
        .listArtists(baseUrl: baseUrl, limit: kCatalogDefaultPageSize);

    switch (result) {
      case ArtistListSuccess(:final response):
        final List<Artist> items = response.items
            .map(_artistFromSummary)
            .toList(growable: false);
        state = state.copyWith(
          artistListStatus: items.isEmpty
              ? CatalogListStatus.empty
              : CatalogListStatus.loaded,
          artists: items,
          artistListCursor: response.nextCursor,
          clearArtistListCursor: response.nextCursor == null,
          clearArtistListError: true,
          isRefreshingArtists: false,
        );
      case ArtistListFailure(:final code):
        state = state.copyWith(
          artistListStatus: CatalogListStatus.error,
          artistListError: code,
          isRefreshingArtists: false,
        );
    }
  }

  /// Página siguiente, con el cursor opaco que dejó la anterior. Los ítems
  /// ya cargados **nunca se pierden**: si esta página falla, se quedan tal
  /// como estaban y solo se expone el error (M6 §7 paso 7, requisito de
  /// pruebas). Tampoco se duplican: un artista que ya esté en la lista no
  /// se vuelve a añadir, aunque el servidor lo repitiera entre páginas.
  Future<void> loadMoreArtists() async {
    final String? baseUrl = _baseUrl();
    final String? cursor = state.artistListCursor;
    if (baseUrl == null ||
        cursor == null ||
        state.isLoadingMoreArtists ||
        state.artistListStatus != CatalogListStatus.loaded) {
      return;
    }

    state = state.copyWith(isLoadingMoreArtists: true);

    final ArtistListResult result = await ref
        .read(catalogRepositoryProvider)
        .listArtists(
          baseUrl: baseUrl,
          limit: kCatalogDefaultPageSize,
          cursor: cursor,
        );

    switch (result) {
      case ArtistListSuccess(:final response):
        final Set<String> knownIds = <String>{
          for (final Artist artist in state.artists) artist.id,
        };
        final List<Artist> appended = <Artist>[
          ...state.artists,
          for (final ArtistSummaryResponse summary in response.items)
            if (knownIds.add(summary.id)) _artistFromSummary(summary),
        ];
        state = state.copyWith(
          artists: appended,
          artistListCursor: response.nextCursor,
          clearArtistListCursor: response.nextCursor == null,
          isLoadingMoreArtists: false,
          clearArtistListError: true,
        );
      case ArtistListFailure(:final code):
        state = state.copyWith(
          isLoadingMoreArtists: false,
          artistListError: code,
        );
    }
  }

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

    final ArtistDetailResult result = await ref
        .read(catalogRepositoryProvider)
        .getArtist(baseUrl: baseUrl, artistId: artistId);

    switch (result) {
      case ArtistDetailSuccess(:final response):
        state = state.copyWith(
          artistDetailStatus: CatalogDetailStatus.loaded,
          artistDetailArtist: _artistFromDetail(response),
          artistDetailCanFollow: response.canFollowArtist,
          artistDetailIsFollowed: response.isFollowed,
          artistDetailAlbums: response.albums
              .map(
                (AlbumSummaryResponse album) => _albumFromSummary(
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

  /// El álbum que se está sondeando ahora mismo, o `null` si ninguno. Solo
  /// para que la pantalla de álbum pueda comprobar, en su propio `dispose`,
  /// si sigue siendo la dueña del objetivo antes de borrarlo -- es un
  /// recurso compartido entre pantallas y la que se va no puede borrarlo a
  /// ciegas si otra ya lo reclamó primero.
  String? get polledAlbumId => _polledAlbumId;

  /// Declara qué álbum debe sondearse mientras tenga filas vivas (ADR-0009
  /// §1). Lo llama la pantalla de álbum en `initState`/`didUpdateWidget`,
  /// al reaparecer tras desechar la pantalla que la tapaba
  /// (`RouteAware.didPopNext`), y con `null` al salir de verdad
  /// (`dispose`, solo si todavía es la dueña). No dispara ninguna petición
  /// por sí sola -- eso lo decide `loadAlbum` al terminar, que es quien
  /// sabe si lo que acaba de llegar todavía tiene algo vivo.
  void setAlbumPollingTarget(String? albumId) {
    // Una pantalla pidiendo sondeo es la prueba de que hay algo en
    // primer plano reclamándolo: si `_pollingPaused` seguía en `true` por
    // una pantalla anterior que se desechó sin que le llegara el
    // `resumed` que lo habría limpiado (p. ej. justo la que perdió esta
    // carrera), este objetivo no puede quedarse huérfano de sondeo para
    // siempre solo porque nadie disparó ese `resumed`. Se comprueba antes
    // del *early return* de abajo a propósito: también cubre reclamar el
    // mismo álbum que ya era el objetivo.
    if (albumId != null && _pollingPaused) {
      _pollingPaused = false;
    }
    if (_polledAlbumId == albumId) {
      return;
    }
    _polledAlbumId = albumId;
    _consecutiveAlbumPollErrors = 0;
    // Álbum distinto, ventana de observación distinta: la rampa de
    // kAlbumPollRampUp vuelve a empezar por el escalón rápido.
    _albumPollRampUpIndex = 0;
    // Invalida cualquier tick ya programado para el álbum que se deja de
    // mirar: sin esto, cambiar de álbum y volver no detendría el sondeo
    // del anterior.
    _pollGeneration++;
  }

  /// Pausa el sondeo sin tocar la red (regla de higiene 4: el manejador de
  /// pausa es síncrono). Se llama desde `inactive`/`hidden`/`paused`/
  /// `detached` del ciclo de vida de la app.
  void pauseAlbumPolling() {
    _pollingPaused = true;
    _pollGeneration++;
  }

  /// Reanuda el sondeo al volver a primer plano. El dato visible es viejo
  /// por definición (regla de higiene 3), así que se vuelve a pedir el
  /// álbum de inmediato; la propia `loadAlbum` decide, al terminar, si hace
  /// falta reprogramar el intervalo.
  void resumeAlbumPolling() {
    if (!_pollingPaused) {
      return;
    }
    _pollingPaused = false;
    final String? albumId = _polledAlbumId;
    if (albumId != null) {
      unawaited(loadAlbum(albumId));
    }
  }

  /// `GET /api/v1/albums/{album_id}`.
  ///
  /// Mismo patrón de refresco silencioso que `loadArtists` (M6-E): si el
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
    final AlbumDetailResult result = await ref
        .read(catalogRepositoryProvider)
        .getAlbum(baseUrl: baseUrl, albumId: albumId);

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
        _consecutiveAlbumPollErrors = 0;
        final TrackList trackList = _trackListFromAlbumDetail(response);
        state = state.copyWith(
          albumDetailStatus: CatalogDetailStatus.loaded,
          albumDetailAlbum: _albumFromDetail(response),
          albumDetailTrackList: trackList,
          albumDetailCanSave: response.canSaveAlbum,
          albumDetailIsSaved: response.isSaved,
          clearAlbumDetailError: true,
        );
        _scheduleNextAlbumPollIfNeeded(albumId, trackList);
      case AlbumDetailFailure(:final code, :final retryAfter):
        if (!hasVisibleAlbum) {
          state = state.copyWith(
            albumDetailStatus: CatalogDetailStatus.error,
            albumDetailError: code,
          );
        }
        // Con álbum ya visible, un sondeo fallido no lo tira (regla de
        // higiene 5: "el sondeo solo observa"): se ignora en pantalla y
        // solo mueve el espaciado del próximo intento.
        _scheduleNextAlbumPollAfterError(albumId, retryAfter);
    }
  }

  /// Programa el próximo sondeo si, tras una carga con éxito, [albumId]
  /// sigue siendo el álbum que la pantalla quiere ver sondeado y todavía
  /// le queda alguna fila viva. Es la regla de higiene 1: sin filas vivas,
  /// no hay temporizador -- el sondeo se para solo. Y, lo mismo de
  /// importante aunque no tenga número de regla propio: **nunca más de
  /// uno** -- cada llamada a [_scheduleAlbumPollTick] invalida cualquier
  /// tick agendado antes, así que una segunda llamada (p. ej. un Download
  /// pulsado mientras ya había un tick esperando) no deja dos cadenas
  /// corriendo en paralelo.
  void _scheduleNextAlbumPollIfNeeded(String albumId, TrackList trackList) {
    if (_polledAlbumId != albumId || _pollingPaused) {
      return;
    }
    if (!hasLiveAcquisitionRows(trackList.items)) {
      return;
    }
    _scheduleAlbumPollTick(albumId, _nextAlbumPollDelay());
  }

  /// Siguiente espaciado del camino feliz: el escalón que toque de
  /// [kAlbumPollRampUp], o [kAlbumPollInterval] en cuanto la rampa se agota.
  /// Cada llamada avanza el escalón -- este método solo lo invoca
  /// [_scheduleNextAlbumPollIfNeeded], una vez por tick programado.
  Duration _nextAlbumPollDelay() {
    final Duration delay = pollRampUpDelay(_albumPollRampUpIndex);
    _albumPollRampUpIndex++;
    return delay;
  }

  /// Igual que [_scheduleNextAlbumPollIfNeeded] pero tras un fallo: solo
  /// reprograma si la última foto conocida de este álbum todavía tenía
  /// algo vivo (un error de lectura no puede resucitar un sondeo que ya se
  /// había parado por falta de filas vivas), y espacia el intento según el
  /// `Retry-After` del servidor o, si no vino, el backoff local.
  void _scheduleNextAlbumPollAfterError(String albumId, Duration? retryAfter) {
    if (_polledAlbumId != albumId || _pollingPaused) {
      return;
    }
    final TrackList? current = state.albumDetailTrackList;
    if (current == null ||
        current.id != albumId ||
        !hasLiveAcquisitionRows(current.items)) {
      return;
    }
    _consecutiveAlbumPollErrors++;
    _scheduleAlbumPollTick(albumId, retryAfter ?? _albumPollBackoffDelay());
  }

  /// Espaciado tras errores consecutivos (regla de higiene 6): dobla en
  /// cada fallo seguido hasta [kAlbumPollMaxBackoff], en vez de insistir
  /// cada [kAlbumPollInterval] contra un servidor que ya está respondiendo
  /// mal.
  Duration _albumPollBackoffDelay() {
    return pollBackoffDelay(_consecutiveAlbumPollErrors);
  }

  void _scheduleAlbumPollTick(String albumId, Duration delay) {
    // La invariante no es solo "sin filas vivas, no hay temporizador"
    // (higiene 1): es "nunca más de uno vivo a la vez". `AlbumPollScheduler`
    // no devuelve un `Timer` cancelable, así que no hay forma de matar el
    // tick ya programado antes de programar este -- salvo subir la propia
    // generación, que es lo que `_onAlbumPollTick` ya comprueba. Al subirla
    // aquí, *cualquier* tick agendado antes de esta llamada queda con una
    // generación vieja y se ignora en cuanto llegue, aunque nadie haya
    // pausado ni cambiado de álbum. Sin este incremento, un segundo
    // `loadAlbum` que termine con éxito mientras el primer tick todavía
    // espera (Download pulsado a mitad de un intervalo, o
    // `resumeAlbumPolling` solapado con un tick en vuelo) deja dos cadenas
    // de temporizadores vivas en paralelo.
    _pollGeneration++;
    final int tickGeneration = _pollGeneration;
    final AlbumPollScheduler schedule = ref.read(albumPollSchedulerProvider);
    schedule(delay, () => _onAlbumPollTick(albumId, tickGeneration));
  }

  void _onAlbumPollTick(String albumId, int tickGeneration) {
    if (!ref.mounted) {
      // El contenedor se desechó (cierre de sesión, hot restart) mientras
      // este tick esperaba: tocar `state` aquí reventaría.
      return;
    }
    if (tickGeneration != _pollGeneration) {
      // Generación obsoleta: se cambió de álbum, se pausó o se reanudó
      // mientras este tick esperaba su turno.
      return;
    }
    if (_polledAlbumId != albumId || _pollingPaused) {
      return;
    }
    unawaited(loadAlbum(albumId));
  }

  /// Pinta en la fila de [trackId] el estado que acaba de devolver
  /// `POST /me/downloads`, sin volver a pedir nada (hallazgo del owner,
  /// M13): la respuesta ya trae el estado del job, así que la fila puede
  /// reflejarlo de inmediato en vez de quedarse en `notAvailable` mientras
  /// el toast dice otra cosa.
  ///
  /// Esto **no** es progreso por byte -- `percent`/`speed_bps`/`eta_s` siguen
  /// siendo de M16 -- sino la foto del instante en que se pidió: sin el
  /// sondeo de `loadAlbum` (ADR-0009 §1, `_scheduleNextAlbumPollIfNeeded`
  /// más abajo), esta fila se habría quedado así hasta recargar la
  /// pantalla a mano. Por eso `downloadProgress` se borra explícitamente en
  /// vez de reusar el de la fila anterior.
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
    // pista recién disponible llega por el sondeo del álbum, que ya existe
    // y ya refresca esta fila con lo que `TrackListItemResponse` sí trae.
    final TrackListItem provisional = TrackListItem(
      track: current.track,
      artwork: current.artwork,
      availability: response.rowAvailability,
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
    // Un Download recién pedido puede ser justo lo que deja la primera fila
    // viva de este álbum (ADR-0009 §1): si todavía no había sondeo
    // corriendo porque no hacía falta, esto es lo que lo arranca.
    _scheduleNextAlbumPollIfNeeded(list.id, updatedList);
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
  /// reprograma el sondeo: cancelar quita una fila viva, nunca añade una.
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
