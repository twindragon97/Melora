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
import '../data/api/search_responses.dart' show ExternalArtistOnServer;
import '../data/api/catalog_result.dart';
import '../data/api/downloads_responses.dart';
import '../data/api/response_artworks.dart';
import '../domain/album.dart';
import '../domain/artist.dart';
import '../domain/session.dart';
import '../domain/track.dart';
import '../domain/track_list.dart';
import '../domain/user_state.dart';
import '../domain/user.dart';
import 'artwork_store.dart';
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
    artworkId: response.artwork?.artworkId,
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
    artworkId: response.artwork?.artworkId,
    // La ficha de álbum dentro de un artista no trae `items[]` (solo
    // `GET /api/v1/albums/{id}` los trae): sin pistas que enumerar aquí, se
    // deja vacía en vez de inventar ids.
    trackIds: const <String>[],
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
    artworkId: track.artwork?.artworkId ?? track.album?.artwork?.artworkId,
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
    availability: item.availability,
    downloadProgress: item.downloadProgress,
    playbackState: item.playbackState,
    duration: duration,
    availableActions: item.availableActions,
    // `user_state` viaja junto al objeto de catálogo, no dentro (§6.5).
    userState: TrackUserState(isLiked: item.userState.isLiked),
    acquisitionJob: item.acquisitionJob,
    isUpstreamUnavailable: item.upstreamAvailable == false,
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
    this.artistDetailRedirectedFrom,
    this.artistDetailOnServer,
    required this.artistDetailError,
  });

  const ServerCatalogState.initial()
    : artistDetailStatus = CatalogDetailStatus.idle,
      artistDetailArtist = null,
      artistDetailAlbums = null,
      artistDetailCanFollow = false,
      artistDetailIsFollowed = false,
      artistDetailBrowseId = null,
      artistDetailRedirectedFrom = null,
      artistDetailOnServer = null,
      artistDetailError = null;

  final CatalogDetailStatus artistDetailStatus;
  final Artist? artistDetailArtist;
  final List<Album>? artistDetailAlbums;

  /// El servidor anunció `follow_artist` (M10 C9) y lo que decía
  /// `user_state.is_followed`. La verdad en pantalla es `override ?? isFollowed`.
  final bool artistDetailCanFollow;
  final bool artistDetailIsFollowed;

  /// Canal de YouTube Music del artista cargado (M10 v2 B.1), o `null`.
  final String? artistDetailBrowseId;

  /// Id pedido cuando el cargado es el artista en el que se fusionó, o `null`.
  final String? artistDetailRedirectedFrom;

  /// Canal vivo del artista cargado, sólo si el detalle es de la ruta
  /// `requestedId`: el estado es global y, antes de que `loadArtist` lo pise,
  /// puede traer otro artista. Vale el id pedido o una redirección desde él;
  /// cualquier otra combinación es de otra ruta.
  String? browseIdForRoute(String requestedId) {
    final bool isThisRoute =
        artistDetailArtist?.id == requestedId ||
        artistDetailRedirectedFrom == requestedId;
    return isThisRoute ? artistDetailBrowseId : null;
  }

  /// Lo que el servidor tiene del artista (pistas para la página de reserva).
  final ExternalArtistOnServer? artistDetailOnServer;
  final CatalogErrorCode? artistDetailError;

  ServerCatalogState copyWith({
    CatalogDetailStatus? artistDetailStatus,
    Artist? artistDetailArtist,
    List<Album>? artistDetailAlbums,
    bool? artistDetailCanFollow,
    bool? artistDetailIsFollowed,
    String? artistDetailBrowseId,
    bool clearArtistDetailBrowseId = false,
    String? artistDetailRedirectedFrom,
    bool clearArtistDetailRedirectedFrom = false,
    ExternalArtistOnServer? artistDetailOnServer,
    bool clearArtistDetailOnServer = false,
    CatalogErrorCode? artistDetailError,
    bool clearArtistDetailError = false,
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
      artistDetailRedirectedFrom: clearArtistDetailRedirectedFrom
          ? null
          : (artistDetailRedirectedFrom ?? this.artistDetailRedirectedFrom),
      artistDetailOnServer: clearArtistDetailOnServer
          ? null
          : (artistDetailOnServer ?? this.artistDetailOnServer),
      artistDetailError: clearArtistDetailError
          ? null
          : (artistDetailError ?? this.artistDetailError),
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
        other.artistDetailRedirectedFrom == artistDetailRedirectedFrom &&
        other.artistDetailOnServer == artistDetailOnServer &&
        other.artistDetailError == artistDetailError;
  }

  @override
  int get hashCode => Object.hash(
    artistDetailStatus,
    artistDetailArtist,
    artistDetailAlbums == null ? null : Object.hashAll(artistDetailAlbums!),
    artistDetailCanFollow,
    artistDetailIsFollowed,
    artistDetailBrowseId,
    artistDetailRedirectedFrom,
    artistDetailOnServer,
    artistDetailError,
  );

  @override
  String toString() =>
      'ServerCatalogState(artistDetailStatus: $artistDetailStatus)';
}

/// Techo del espaciado entre lecturas tras errores consecutivos de Descargas
/// (regla de higiene "ante error, no machaques"). Sin tope, un fallo
/// persistente duplicaría el intervalo sin límite hasta minutos disparatados.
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
/// que el servidor ya evita no anunciando `try_again`. Si el servidor empieza a servir más
/// (M14, bulk...), esta lista crece con él.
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
///
/// `reprioritise` (`reprioritize_own`, M15) sigue la misma idea y no está en
/// [_servedTrackActions]: el servidor la anuncia solo en filas en cola de un
/// lote, no en las sueltas. Una fila optimista que acaba de pasar a `queued`
/// no sabe de cuál de las dos es, así que la conserva solo si ya la traía.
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
  final bool announcesReprioritise = item.availableActions.contains(
    TrackAction.reprioritise,
  );
  return trackActionsFor(item, permissions)
      .where(
        (TrackAction action) =>
            _servedTrackActions.contains(action) ||
            (announcesLike && _likeFamily.contains(action)) ||
            (announcesReprioritise && action == TrackAction.reprioritise),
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

class ServerCatalogController extends Notifier<ServerCatalogState> {
  /// Sube cuando la sesión termina o cambia de usuario. `loadArtist` y
  /// `loadAlbum` la capturan antes del `await` y descartan su respuesta si
  /// cambió: desde M10 lo que traen es privado (`isSaved`, `isFollowed`, el
  /// `userState` de cada fila), y una respuesta pedida por A que llega con B
  /// ya dentro no puede pintarse. Mismo patrón que
  /// `LikedSongsController.sessionGeneration`.
  int _sessionGeneration = 0;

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
        ref
            .read(artworkStoreProvider.notifier)
            .mergeAll(artworksOfArtistDetail(response));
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
          artistDetailRedirectedFrom: response.redirectedFrom,
          clearArtistDetailRedirectedFrom: response.redirectedFrom == null,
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
