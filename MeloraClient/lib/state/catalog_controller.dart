/// Controlador de catálogo: fuente de verdad de la disponibilidad
/// **global** y punto donde se aplica la proyección de privacidad de
/// `D-83` §1 (`m0-client-architecture.md` §6, bloque B3a).
///
/// Riverpod 3: `Notifier` + `NotifierProvider`, `Ref` no genérico.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../app/routing/routes.dart';
import '../domain/album.dart';
import '../domain/artist.dart';
import '../domain/artwork.dart';
import '../domain/download.dart';
import '../domain/spotify_import.dart' as domain_spotify;
import '../domain/track.dart';
import '../domain/track_list.dart';
import '../domain/user_state.dart';
import '../domain/user.dart';
import '../mock/mock_catalog.dart' as mock_catalog;

/// Estado inmutable del catálogo global. Solo el bloque de descargas
/// (fuera de alcance de B3a) muta `globalAvailability`,
/// `requestersByTrackId` y `progressByTrackId`; este bloque solo lee.
class CatalogState {
  const CatalogState({
    required this.globalAvailability,
    required this.requestersByTrackId,
    required this.progressByTrackId,
    required this.candidatesByTrackId,
  });

  final Map<String, Availability> globalAvailability;
  final Map<String, Set<String>> requestersByTrackId;
  final Map<String, DownloadProgress> progressByTrackId;
  final Map<String, List<MatchCandidate>> candidatesByTrackId;

  CatalogState copyWith({
    Map<String, Availability>? globalAvailability,
    Map<String, Set<String>>? requestersByTrackId,
    Map<String, DownloadProgress>? progressByTrackId,
    Map<String, List<MatchCandidate>>? candidatesByTrackId,
  }) {
    return CatalogState(
      globalAvailability: globalAvailability ?? this.globalAvailability,
      requestersByTrackId: requestersByTrackId ?? this.requestersByTrackId,
      progressByTrackId: progressByTrackId ?? this.progressByTrackId,
      candidatesByTrackId: candidatesByTrackId ?? this.candidatesByTrackId,
    );
  }

  @override
  bool operator ==(Object other) {
    if (identical(this, other)) {
      return true;
    }
    return other is CatalogState &&
        _mapEquals(other.globalAvailability, globalAvailability) &&
        _requestersEqual(other.requestersByTrackId, requestersByTrackId) &&
        _mapEquals(other.progressByTrackId, progressByTrackId) &&
        _candidatesEqual(other.candidatesByTrackId, candidatesByTrackId);
  }

  @override
  int get hashCode => Object.hash(
    Object.hashAllUnordered(
      globalAvailability.entries.map((e) => Object.hash(e.key, e.value)),
    ),
    Object.hashAllUnordered(
      requestersByTrackId.entries.map(
        (e) => Object.hash(e.key, Object.hashAllUnordered(e.value)),
      ),
    ),
    Object.hashAllUnordered(
      progressByTrackId.entries.map((e) => Object.hash(e.key, e.value)),
    ),
    Object.hashAllUnordered(
      candidatesByTrackId.entries.map(
        (e) => Object.hash(e.key, Object.hashAll(e.value)),
      ),
    ),
  );

  @override
  String toString() => 'CatalogState(tracks: ${globalAvailability.length})';
}

/// Resultado de [CatalogController.searchTracks]: reparto entre lo que ya
/// está en el servidor del usuario y lo que no.
class CatalogSearchResults {
  const CatalogSearchResults({
    required this.query,
    required this.onYourServer,
    required this.notOnYourServerYet,
  });

  final String query;
  final List<TrackListItem> onYourServer;
  final List<TrackListItem> notOnYourServerYet;
}

// Índices por id, construidos una sola vez a partir de las listas del
// mock: `mock_catalog.dart` solo da listas, no mapas, y recorrerlas de
// forma lineal en cada consulta sería un coste innecesario con 76 pistas.
final Map<String, Track> _tracksById = <String, Track>{
  for (final Track track in mock_catalog.catalogTracks) track.id: track,
};
final Map<String, Album> _albumsById = <String, Album>{
  for (final Album album in mock_catalog.catalogAlbums) album.id: album,
};
final Map<String, Artist> _artistsById = <String, Artist>{
  for (final Artist artist in mock_catalog.catalogArtists) artist.id: artist,
};

class CatalogController extends Notifier<CatalogState> {
  @override
  CatalogState build() {
    return CatalogState(
      globalAvailability: Map<String, Availability>.of(
        mock_catalog.initialGlobalAvailability,
      ),
      requestersByTrackId: <String, Set<String>>{
        for (final MapEntry<String, Set<String>> entry
            in mock_catalog.requestersByTrackId.entries)
          entry.key: Set<String>.of(entry.value),
      },
      progressByTrackId: Map<String, DownloadProgress>.of(
        mock_catalog.initialDownloadProgressByTrackId,
      ),
      candidatesByTrackId: <String, List<MatchCandidate>>{
        for (final MapEntry<String, List<MatchCandidate>> entry
            in mock_catalog.matchCandidatesByTrackId.entries)
          entry.key: List<MatchCandidate>.of(entry.value),
      },
    );
  }

  /// Construye los `TrackListItem` de [trackIds] ya proyectados para
  /// [viewerUserId]: aplica `projectAvailabilityForUser`, el like del
  /// usuario, el estado de reproducción y las acciones derivadas.
  ///
  /// Regla crítica de privacidad (`D-83` §1): si la disponibilidad
  /// proyectada difiere de la global (porque se ocultó una descarga
  /// ajena), el `DownloadProgress` **no se adjunta**, aunque exista en
  /// `progressByTrackId`. Adjuntarlo sería la misma fuga por otra vía.
  List<TrackListItem> buildTrackListItems({
    required List<String> trackIds,
    required String viewerUserId,
    required Set<Permission> viewerPermissions,
    String? nowPlayingTrackId,
    PlaybackState nowPlayingState = PlaybackState.idle,
  }) {
    final bool viewerCanSeeGlobalQueue = viewerPermissions.contains(
      Permission.downloadsQueueRead,
    );

    final List<TrackListItem> items = <TrackListItem>[];

    for (final String trackId in trackIds) {
      final Track? rawTrack = trackById(trackId);
      if (rawTrack == null) {
        // Referencia a una pista que no existe en el catálogo: se omite
        // en vez de inventar una fila vacía.
        continue;
      }

      final Availability globalState =
          state.globalAvailability[trackId] ?? Availability.notAvailable;
      final bool userIsRequester =
          state.requestersByTrackId[trackId]?.contains(viewerUserId) ?? false;

      final Availability projected = projectAvailabilityForUser(
        globalState: globalState,
        userIsRequester: userIsRequester,
        viewerCanSeeGlobalQueue: viewerCanSeeGlobalQueue,
      );

      final Track track = rawTrack;

      final PlaybackState playbackState = trackId == nowPlayingTrackId
          ? nowPlayingState
          : PlaybackState.idle;

      // Si la proyección no cambió el estado (es decir, el usuario puede
      // ver el estado real), se adjunta el progreso si existe. Si la
      // proyección lo ocultó, `projected != globalState` y el progreso se
      // omite: esta comparación es la misma regla de privacidad aplicada
      // una vez, sin duplicar la condición `userIsRequester ||
      // viewerCanSeeGlobalQueue`.
      final DownloadProgress? downloadProgress = projected == globalState
          ? state.progressByTrackId[trackId]
          : null;

      final Artwork artwork =
          mock_catalog.artworkById[track.artworkId] ??
          Artwork(id: track.artworkId);

      final TrackListItem provisional = TrackListItem(
        track: track,
        artwork: artwork,
        availability: projected,
        downloadProgress: downloadProgress,
        playbackState: playbackState,
        duration: track.duration,
        availableActions: const <TrackAction>[],
        userState: const TrackUserState(),
      );

      items.add(
        provisional.copyWith(
          availableActions: <TrackAction>[
            for (final TrackAction action in trackActionsFor(
              provisional,
              viewerPermissions,
            ))
              // Estas filas son del catálogo simulado de M0: su id no existe en
              // el servidor y un `PUT` de like acabaría en 404. El like sólo lo
              // ofrecen las filas reales (las del servidor, o las de la cola,
              // que lo derivan en `QueueScreen`).
              if (action != TrackAction.like && action != TrackAction.unlike)
                action,
          ],
        ),
      );
    }

    return items;
  }

  /// Construye una [TrackList] completa, con el resumen agregado calculado
  /// **sobre los estados ya proyectados** (nunca sobre `globalAvailability`
  /// directamente): de lo contrario el recuento filtraría la privacidad de
  /// `D-83` por otra vía.
  TrackList buildTrackList({
    required String id,
    required TrackListKind kind,
    required String title,
    String? subtitle,
    String? artworkId,
    required List<String> trackIds,
    required String viewerUserId,
    required Set<Permission> viewerPermissions,
    String? nowPlayingTrackId,
    PlaybackState nowPlayingState = PlaybackState.idle,
  }) {
    final List<TrackListItem> items = buildTrackListItems(
      trackIds: trackIds,
      viewerUserId: viewerUserId,
      viewerPermissions: viewerPermissions,
      nowPlayingTrackId: nowPlayingTrackId,
      nowPlayingState: nowPlayingState,
    );

    return TrackList(
      id: id,
      kind: kind,
      title: title,
      subtitle: subtitle,
      artworkId: artworkId,
      items: items,
      summary: TrackListDownloadSummary.from(items),
    );
  }

  Track? trackById(String id) => _tracksById[id];

  Album? albumById(String id) => _albumsById[id];

  Artist? artistById(String id) => _artistsById[id];

  /// Ruta de la página de un artista. Este catálogo es el simulado de M0 y
  /// nunca conoce un id del servidor (misma convención que `trackById`), así
  /// que un id que no está aquí es del servidor y va a la página real.
  String artistRoute(String id) =>
      artistById(id) == null ? Routes.catalogArtist(id) : Routes.artist(id);

  /// Ídem para un álbum; ver [artistRoute].
  String albumRoute(String id) =>
      albumById(id) == null ? Routes.catalogAlbum(id) : Routes.album(id);

  /// Artwork de un álbum, artista o pista, con el degradado y las iniciales
  /// con que se dibuja la portada. `null` si no hay artwork para ese id, y
  /// entonces la portada se deriva del texto.
  Artwork? artworkOf(String? artworkId) =>
      artworkId == null ? null : mock_catalog.artworkById[artworkId];

  List<Track> tracksOfAlbum(String albumId) {
    final Album? album = albumById(albumId);
    if (album == null) {
      return const <Track>[];
    }
    final List<Track> tracks = <Track>[];
    for (final String trackId in album.trackIds) {
      final Track? track = trackById(trackId);
      if (track != null) {
        tracks.add(track);
      }
    }
    return List.unmodifiable(tracks);
  }

  List<Track> tracksOfArtist(String artistId) {
    final Artist? artist = artistById(artistId);
    if (artist == null) {
      return const <Track>[];
    }
    return <Track>[
      for (final String albumId in artist.albumIds) ...tracksOfAlbum(albumId),
    ];
  }

  /// Busca [query] por título, artista o álbum y reparte los resultados
  /// entre `onYourServer` y `notOnYourServerYet`.
  ///
  /// Usa el estado **global** de disponibilidad directamente, sin pasar
  /// por `projectAvailabilityForUser`: `available` y `notAvailable` se
  /// proyectan igual para cualquier usuario (ver esa función en
  /// `domain/track_list.dart`), así que el resultado de "¿está en mi
  /// servidor?" es idéntico proyectado o sin proyectar. No hace falta
  /// contexto de usuario aquí y no se filtra ninguna información de
  /// `D-83` (esa función solo protege *quién* la está descargando, no si
  /// el audio existe).
  /// Busca en el catálogo y reparte los resultados entre "On your server" y
  /// "Not on your server yet".
  ///
  /// Devuelve `TrackListItem`, no `Track`, por dos motivos que no son de
  /// comodidad:
  ///
  /// 1. Una fila de resultados tiene que enseñar su estado y su acción igual
  ///    que cualquier otra lista (`D-82` §4). Si aquí devolviéramos `Track`
  ///    pelado, la pantalla de búsqueda tendría que volver a derivar estado y
  ///    acciones por su cuenta, que es justo lo que la especificación prohíbe.
  /// 2. El reparto se hace sobre la disponibilidad **proyectada**, no sobre la
  ///    global. Una pista que está descargando otro usuario cae en "Not on your
  ///    server yet" sin progreso, y la misma pista, si la pediste tú, cae ahí
  ///    pero mostrando su descarga. Repartir por el estado global filtraría
  ///    actividad ajena (`D-83` §1).
  CatalogSearchResults searchTracks(
    String query, {
    required String viewerUserId,
    required Set<Permission> viewerPermissions,
    String? nowPlayingTrackId,
    PlaybackState nowPlayingState = PlaybackState.idle,
  }) {
    final String normalizedQuery = query.trim().toLowerCase();
    if (normalizedQuery.isEmpty) {
      return CatalogSearchResults(
        query: query,
        onYourServer: const <TrackListItem>[],
        notOnYourServerYet: const <TrackListItem>[],
      );
    }

    final List<String> matchingIds = <String>[
      for (final Track track in mock_catalog.catalogTracks)
        if (track.title.toLowerCase().contains(normalizedQuery) ||
            track.artistName.toLowerCase().contains(normalizedQuery) ||
            (track.albumName?.toLowerCase().contains(normalizedQuery) ?? false))
          track.id,
    ];

    final List<TrackListItem> items = buildTrackListItems(
      trackIds: matchingIds,
      viewerUserId: viewerUserId,
      viewerPermissions: viewerPermissions,
      nowPlayingTrackId: nowPlayingTrackId,
      nowPlayingState: nowPlayingState,
    );

    final List<TrackListItem> onYourServer = <TrackListItem>[];
    final List<TrackListItem> notOnYourServerYet = <TrackListItem>[];
    for (final TrackListItem item in items) {
      if (item.availability == Availability.available) {
        onYourServer.add(item);
      } else {
        notOnYourServerYet.add(item);
      }
    }

    return CatalogSearchResults(
      query: query,
      onYourServer: List.unmodifiable(onYourServer),
      notOnYourServerYet: List.unmodifiable(notOnYourServerYet),
    );
  }

  /// Álbumes cuyo título o artista contiene [query], sin distinguir
  /// mayúsculas. Sin contexto de usuario: un álbum del catálogo no revela
  /// actividad de nadie (`D-83` solo protege quién descarga qué).
  List<Album> searchAlbums(String query) {
    final String normalized = query.trim().toLowerCase();
    if (normalized.isEmpty) {
      return const <Album>[];
    }
    return List<Album>.unmodifiable(<Album>[
      for (final Album album in mock_catalog.catalogAlbums)
        if (album.title.toLowerCase().contains(normalized) ||
            album.artistName.toLowerCase().contains(normalized))
          album,
    ]);
  }

  /// Artistas cuyo nombre contiene [query], sin distinguir mayúsculas.
  List<Artist> searchArtists(String query) {
    final String normalized = query.trim().toLowerCase();
    if (normalized.isEmpty) {
      return const <Artist>[];
    }
    return List<Artist>.unmodifiable(<Artist>[
      for (final Artist artist in mock_catalog.catalogArtists)
        if (artist.name.toLowerCase().contains(normalized)) artist,
    ]);
  }

  /// Detecta una URL de playlist de Spotify (`D-30`). La regla vive en
  /// `domain/spotify_import.dart`: aquí solo se expone a las pantallas que
  /// ya tienen el catálogo a mano.
  bool isSpotifyPlaylistUrl(String query) =>
      domain_spotify.isSpotifyPlaylistUrl(query);

  // ---------------------------------------------------------------------
  // Mutadores del trabajo global de adquisición (bloque B3c,
  // `DownloadsController`). `CatalogController` sigue siendo la única
  // fuente de verdad de `globalAvailability`, `requestersByTrackId` y
  // `progressByTrackId`: estos son los únicos puntos donde algo externo
  // los toca, y solo `DownloadsController` los llama. `DownloadsController`
  // decide CUÁNDO llamarlos (idempotencia, concurrencia, equidad); estos
  // métodos solo aplican el cambio.
  // ---------------------------------------------------------------------

  /// Disponibilidad global actual de [trackId] (`notAvailable` si no hay
  /// entrada). Lectura sin proyectar por usuario: solo debe usarla quien ya
  /// tenga autoridad sobre el trabajo global.
  Availability globalAvailabilityOf(String trackId) =>
      state.globalAvailability[trackId] ?? Availability.notAvailable;

  /// Solicitantes actuales de [trackId] (copia inmutable, nunca `null`).
  Set<String> requestersOf(String trackId) => Set<String>.unmodifiable(
    state.requestersByTrackId[trackId] ?? const <String>{},
  );

  /// Progreso actual de [trackId], o `null` si no hay descarga en curso.
  DownloadProgress? progressOf(String trackId) =>
      state.progressByTrackId[trackId];

  /// Candidatos de coincidencia de [trackId] para un estado `needsPick`
  /// (lista vacía si no hay ninguno).
  List<MatchCandidate> candidatesOf(String trackId) =>
      List<MatchCandidate>.unmodifiable(
        state.candidatesByTrackId[trackId] ?? const <MatchCandidate>[],
      );

  /// Añade a [userId] como solicitante del trabajo global de [trackId]
  /// (`D-82` §1, regla de idempotencia).
  ///
  /// - Si el estado global era `notAvailable`, no hay trabajo: se crea uno
  ///   nuevo dejando la pista en `queued`. La progresión posterior
  ///   (`queued` → `downloading` → `available`) la conduce quien llama, no
  ///   este método.
  /// - Si ya había un trabajo activo (`matching`, `needsPick`, `queued`,
  ///   `downloading` o `failed`), NO se crea uno nuevo: [userId] se añade
  ///   al `Set` de solicitantes existente, que ya deduplica por sí mismo.
  /// - Sobre `available` no hace nada: el audio ya está en la pool
  ///   compartida y no necesita solicitante.
  void addJobRequester({required String trackId, required String userId}) {
    final Availability current = globalAvailabilityOf(trackId);
    if (current == Availability.available) {
      return;
    }

    final Map<String, Availability> availability = Map<String, Availability>.of(
      state.globalAvailability,
    );
    if (current == Availability.notAvailable) {
      availability[trackId] = Availability.queued;
    }

    final Map<String, Set<String>> requesters = <String, Set<String>>{
      for (final MapEntry<String, Set<String>> entry
          in state.requestersByTrackId.entries)
        entry.key: Set<String>.of(entry.value),
    };
    requesters.putIfAbsent(trackId, () => <String>{}).add(userId);

    state = state.copyWith(
      globalAvailability: availability,
      requestersByTrackId: requesters,
    );
  }

  /// Quita a [userId] de los solicitantes de [trackId]. Si no queda ningún
  /// solicitante y el trabajo seguía activo, se cancela: la pista vuelve a
  /// `notAvailable` y se limpia su progreso. Un trabajo ya `available` no
  /// se toca: el audio compartido no desaparece porque un solicitante
  /// pierda el interés (`D-82` §7).
  void removeJobRequester({required String trackId, required String userId}) {
    final Set<String> updated = Set<String>.of(
      state.requestersByTrackId[trackId] ?? const <String>{},
    );
    if (!updated.remove(userId)) {
      return;
    }

    final Map<String, Set<String>> requesters = <String, Set<String>>{
      for (final MapEntry<String, Set<String>> entry
          in state.requestersByTrackId.entries)
        entry.key: Set<String>.of(entry.value),
    }..[trackId] = updated;

    final Availability current = globalAvailabilityOf(trackId);
    final bool jobWasActive =
        current != Availability.available &&
        current != Availability.notAvailable;

    Map<String, Availability> availability = state.globalAvailability;
    Map<String, DownloadProgress> progress = state.progressByTrackId;
    if (updated.isEmpty && jobWasActive) {
      availability = Map<String, Availability>.of(state.globalAvailability)
        ..[trackId] = Availability.notAvailable;
      progress = Map<String, DownloadProgress>.of(state.progressByTrackId)
        ..remove(trackId);
    }

    state = state.copyWith(
      globalAvailability: availability,
      requestersByTrackId: requesters,
      progressByTrackId: progress,
    );
  }

  /// Fuerza la disponibilidad global de [trackId]. Mutador de bajo nivel:
  /// quien decide CUÁNDO llamarlo (progresión simulada, reintento, elección
  /// de candidato) es el llamador; este método solo aplica el cambio.
  void setJobAvailability(String trackId, Availability availability) {
    final Map<String, Availability> updated = Map<String, Availability>.of(
      state.globalAvailability,
    )..[trackId] = availability;
    state = state.copyWith(globalAvailability: updated);
  }

  /// Sustituye el progreso de [trackId]. `null` lo borra.
  void setJobProgress(String trackId, DownloadProgress? progress) {
    final Map<String, DownloadProgress> updated =
        Map<String, DownloadProgress>.of(state.progressByTrackId);
    if (progress == null) {
      updated.remove(trackId);
    } else {
      updated[trackId] = progress;
    }
    state = state.copyWith(progressByTrackId: updated);
  }

  /// Marca [trackId] como terminado: pasa a `available`, borra su progreso
  /// y sus solicitantes (`available` no se protege por privacidad, `D-83`
  /// §1, así que no hace falta seguir llevando la cuenta de quién lo
  /// pidió).
  void completeJob(String trackId) {
    final Map<String, Availability> availability = Map<String, Availability>.of(
      state.globalAvailability,
    )..[trackId] = Availability.available;
    final Map<String, DownloadProgress> progress =
        Map<String, DownloadProgress>.of(state.progressByTrackId)
          ..remove(trackId);
    final Map<String, Set<String>> requesters = <String, Set<String>>{
      for (final MapEntry<String, Set<String>> entry
          in state.requestersByTrackId.entries)
        entry.key: Set<String>.of(entry.value),
    }..remove(trackId);

    state = state.copyWith(
      globalAvailability: availability,
      progressByTrackId: progress,
      requestersByTrackId: requesters,
    );
  }
}

final NotifierProvider<CatalogController, CatalogState>
catalogControllerProvider = NotifierProvider<CatalogController, CatalogState>(
  CatalogController.new,
);

bool _mapEquals<K, V>(Map<K, V> a, Map<K, V> b) {
  if (a.length != b.length) {
    return false;
  }
  for (final MapEntry<K, V> entry in a.entries) {
    if (!b.containsKey(entry.key) || b[entry.key] != entry.value) {
      return false;
    }
  }
  return true;
}

bool _requestersEqual(Map<String, Set<String>> a, Map<String, Set<String>> b) {
  if (a.length != b.length) {
    return false;
  }
  for (final MapEntry<String, Set<String>> entry in a.entries) {
    final Set<String>? other = b[entry.key];
    if (other == null ||
        other.length != entry.value.length ||
        !other.containsAll(entry.value)) {
      return false;
    }
  }
  return true;
}

bool _candidatesEqual(
  Map<String, List<MatchCandidate>> a,
  Map<String, List<MatchCandidate>> b,
) {
  if (a.length != b.length) {
    return false;
  }
  for (final MapEntry<String, List<MatchCandidate>> entry in a.entries) {
    final List<MatchCandidate>? other = b[entry.key];
    if (other == null || other.length != entry.value.length) {
      return false;
    }
    for (int i = 0; i < other.length; i++) {
      if (other[i] != entry.value[i]) {
        return false;
      }
    }
  }
  return true;
}
