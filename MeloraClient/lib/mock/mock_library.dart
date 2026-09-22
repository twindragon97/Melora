/// Datos **privados del usuario actual** (`joel`), separados del catálogo
/// global de `mock_catalog.dart` (`D-03`, `D-18`).
///
/// Hueco de dominio: no existe un modelo `domain/` para una entrada de
/// historial de reproducción ni para "añadido recientemente". No son
/// variantes de ningún modelo existente (no son pistas, álbumes ni
/// playlists), así que `HistoryEntry` y `RecentlyAddedEntry` se definen
/// aquí, en `mock/`, y no en `domain/`. Si `state/` necesita algo más
/// estructurado, es una decisión para una ADR, no de este bloque.
library;

import 'mock_clock.dart';
import 'mock_users.dart';

import '../domain/library.dart';
import '../domain/playlist.dart';

/// Pistas que le gustan a `joel`. Incluye a propósito `track-thunder`
/// (Thunderstruck), que está en `notAvailable`: una pista sin audio sigue
/// siendo un "like" válido y la UI debe poder mostrarlo (`D-38`).
final Set<String> likedTrackIds = <String>{
  'track-thunder', // liked sin audio (notAvailable)
  'track-back-in-black',
  'track-you-shook-me-all-night-long',
  'track-stairway-to-heaven',
  'track-black-dog',
  'track-the-song-remains-the-same',
  'track-rhapsody',
  'track-we-will-rock-you',
  'track-sweet-child-o-mine',
  'track-paradise-city',
  'track-battery',
  'track-master-of-puppets',
};

/// Playlist "Gym": 10 pistas de ritmo alto.
final Playlist gymPlaylist = Playlist(
  id: 'playlist-gym',
  name: 'Gym',
  description: 'High-energy tracks to push through the last set.',
  ownerId: joel.id,
  trackIds: const <String>[
    'track-back-in-black',
    'track-you-shook-me-all-night-long',
    'track-paradise-city',
    'track-welcome',
    'track-battery',
    'track-master-of-puppets',
    'track-fight-fire-with-fire',
    'track-black-dog',
    'track-rock-and-roll',
    'track-we-will-rock-you',
  ],
  createdAt: MockClock.daysAgo(180),
  updatedAt: MockClock.daysAgo(2),
  origin: PlaylistOrigin.user,
);

/// Playlist "Rock Classics": 15 pistas, las más reconocibles del catálogo.
final Playlist rockClassicsPlaylist = Playlist(
  id: 'playlist-rock-classics',
  name: 'Rock Classics',
  description: 'The essentials, start to finish.',
  ownerId: joel.id,
  trackIds: const <String>[
    'track-thunder',
    'track-back-in-black',
    'track-hells-bells',
    'track-master-of-puppets',
    'track-fade-to-black',
    'track-ride-the-lightning',
    'track-welcome',
    'track-sweet-child-o-mine',
    'track-november-rain',
    'track-stairway-to-heaven',
    'track-black-dog',
    'track-the-song-remains-the-same',
    'track-rhapsody',
    'track-we-are-the-champions',
    'track-somebody-to-love',
  ],
  createdAt: MockClock.daysAgo(360),
  updatedAt: MockClock.daysAgo(10),
  origin: PlaylistOrigin.user,
);

/// Playlist "Late Night": 8 pistas para bajar el ritmo.
final Playlist lateNightPlaylist = Playlist(
  id: 'playlist-late-night',
  name: 'Late Night',
  description: 'Slower cuts for when the night winds down.',
  ownerId: joel.id,
  trackIds: const <String>[
    'track-the-rain-song',
    'track-going-to-california',
    'track-39',
    'track-sweet-lady',
    'track-seaside-rendezvous',
    'track-no-quarter',
    'track-lazing-on-a-sunday-afternoon',
    'track-im-in-love-with-my-car',
  ],
  createdAt: MockClock.daysAgo(90),
  updatedAt: MockClock.daysAgo(30),
  origin: PlaylistOrigin.user,
);

/// Playlist importada desde Spotify (`D-30`, `D-31`), con `Re-sync`
/// pendiente (deshabilitado en M0, §9.3).
final Playlist importedGuitarLegendsPlaylist = Playlist(
  id: 'playlist-imported-guitar-legends',
  name: 'Guitar Legends',
  description: 'Imported from Spotify.',
  ownerId: joel.id,
  trackIds: const <String>[
    'track-stairway-to-heaven',
    'track-sweet-child-o-mine',
    'track-thunder',
    'track-november-rain',
    'track-the-rain-song',
    'track-creeping-death',
  ],
  createdAt: MockClock.daysAgo(14),
  updatedAt: MockClock.daysAgo(14),
  origin: PlaylistOrigin.importedFromSpotify,
  importOrigin: ImportOrigin(
    sourceUrl: 'https://open.spotify.com/playlist/37i9dQZF1DX82Gpe9CVsdC',
    lastSyncedAt: MockClock.daysAgo(14),
  ),
);

/// Las 3 playlists propias de `joel` más la importada de Spotify.
final List<Playlist> userPlaylists = <Playlist>[
  gymPlaylist,
  rockClassicsPlaylist,
  lateNightPlaylist,
  importedGuitarLegendsPlaylist,
];

/// Álbumes guardados por `joel` (`D-18`).
final Set<String> savedAlbumIds = <String>{
  'album-acdc-back-in-black',
  'album-metallica-master-of-puppets',
  'album-queen-a-night-at-the-opera',
};

/// Artistas seguidos por `joel` (`D-12`).
final Set<String> followedArtistIds = <String>{
  'artist-acdc',
  'artist-queen',
  'artist-ledzep',
};

/// Historial agrupable por día contra `MockClock` (la UI agrupa por
/// `playedAt.toLocal()`/fecha, este fichero solo da la lista cronológica).
final List<HistoryEntry> playHistory = <HistoryEntry>[
  HistoryEntry(
    trackId: 'track-back-in-black',
    playedAt: MockClock.minutesAgo(18),
  ),
  HistoryEntry(
    trackId: 'track-you-shook-me-all-night-long',
    playedAt: MockClock.minutesAgo(24),
  ),
  HistoryEntry(
    trackId: 'track-we-will-rock-you',
    playedAt: MockClock.hoursAgo(5),
  ),
  HistoryEntry(
    trackId: 'track-we-are-the-champions',
    playedAt: MockClock.hoursAgo(5),
  ),
  HistoryEntry(trackId: 'track-black-dog', playedAt: MockClock.daysAgo(1)),
  HistoryEntry(
    trackId: 'track-going-to-california',
    playedAt: MockClock.daysAgo(1),
  ),
  HistoryEntry(trackId: 'track-battery', playedAt: MockClock.daysAgo(3)),
  HistoryEntry(trackId: 'track-paradise-city', playedAt: MockClock.daysAgo(3)),
  HistoryEntry(
    trackId: 'track-somebody-to-love',
    playedAt: MockClock.daysAgo(7),
  ),
];

final List<RecentlyAddedEntry> recentlyAdded = <RecentlyAddedEntry>[
  RecentlyAddedEntry(
    item: const LibraryItemRef(
      kind: LibraryItemKind.track,
      id: 'track-master-of-puppets',
    ),
    addedAt: MockClock.daysAgo(2),
  ),
  RecentlyAddedEntry(
    item: const LibraryItemRef(
      kind: LibraryItemKind.track,
      id: 'track-stairway-to-heaven',
    ),
    addedAt: MockClock.daysAgo(3),
  ),
  RecentlyAddedEntry(
    item: const LibraryItemRef(
      kind: LibraryItemKind.track,
      id: 'track-rhapsody',
    ),
    addedAt: MockClock.daysAgo(5),
  ),
  // "Recently added" no son solo pistas: la rejilla del móvil enseña sobre todo
  // tarjetas de álbum, y `D-18` cuenta como biblioteca privada los álbumes
  // guardados y los artistas seguidos.
  RecentlyAddedEntry(
    item: const LibraryItemRef(
      kind: LibraryItemKind.album,
      id: 'album-acdc-back-in-black',
    ),
    addedAt: MockClock.daysAgo(6),
  ),
  RecentlyAddedEntry(
    item: const LibraryItemRef(
      kind: LibraryItemKind.artist,
      id: 'artist-queen',
    ),
    addedAt: MockClock.daysAgo(9),
  ),
];
