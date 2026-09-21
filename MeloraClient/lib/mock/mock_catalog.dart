/// Catálogo global (la "pool global" simulada) de M0.
///
/// Todo lo de este fichero es determinista: se construye a partir de listas
/// literales, sin `Random()` ni `DateTime.now()`. Las funciones `buildXxx`
/// existen para que `mock_determinism_test.dart` pueda invocarlas más de una
/// vez y comprobar que el resultado es siempre el mismo; las constantes
/// `catalogXxx` son el resultado ya calculado, listo para que lo consuman
/// los controladores de `state/`.
///
/// Decisión de diseño (huecos de la especificación de dominio): `Track`,
/// `Album` y `Artist` tienen campos "de usuario" (`isLiked`,
/// `isSavedByUser`, `isFollowedByUser`) definidos directamente en el
/// modelo, aunque conceptualmente son datos privados por usuario. Como el
/// catálogo es compartido, aquí siempre valen `false`: es la línea base
/// global. La proyección por usuario (qué le gusta o qué ha guardado
/// `joel`) vive en `mock_library.dart`, que un futuro controlador combinará
/// con este catálogo mediante `copyWith`. Este fichero no hace esa mezcla:
/// solo entrega los datos crudos.
library;

import '../domain/library.dart';
import '../domain/album.dart';
import '../domain/artist.dart';
import '../domain/artwork.dart';
import '../domain/download.dart';
import '../domain/track.dart';

// ---------------------------------------------------------------------
// Semillas de datos: solo título y duración por pista, para no repetir
// 76 veces el mismo boilerplate de `Track(...)`. `_buildTracksFor` y
// `_buildAlbumsFrom` son las únicas funciones que conocen cómo pasar de
// una semilla a un objeto de dominio.
// ---------------------------------------------------------------------

class _TrackSeed {
  const _TrackSeed(this.id, this.title, this.minutes, this.seconds);

  final String id;
  final String title;
  final int minutes;
  final int seconds;

  Duration get duration => Duration(minutes: minutes, seconds: seconds);
}

class _AlbumSeed {
  const _AlbumSeed({
    required this.id,
    required this.title,
    required this.year,
    required this.kind,
    required this.artistId,
    required this.artistName,
    required this.hasArtwork,
    required this.tracks,
  });

  final String id;
  final String title;
  final int year;
  final AlbumKind kind;
  final String artistId;
  final String artistName;
  final bool hasArtwork;
  final List<_TrackSeed> tracks;

  String get artworkId => 'art-$id';
}

/// Estados globales que se salen de la norma ("el resto `available`").
/// Único punto de verdad de las siete excepciones exigidas por
/// `m0-client-architecture.md` §7: quien quiera saber qué pista representa
/// cada estado mira este mapa.
const Map<String, Availability> _specialAvailability = <String, Availability>{
  // Thunderstruck (AC/DC, The Razor's Edge): nadie la ha pedido todavía.
  'track-thunder': Availability.notAvailable,
  // Welcome to the Jungle (Guns N' Roses, Appetite for Destruction): en cola.
  'track-welcome': Availability.queued,
  // Bohemian Rhapsody (Queen, A Night at the Opera): la adquisición falló.
  'track-rhapsody': Availability.failed,
  // Master of Puppets (Metallica, Master of Puppets): 3 candidatos a elegir.
  'track-master-of-puppets': Availability.needsPick,
  // Stairway to Heaven (Led Zeppelin, IV): descargando, pedida por joel.
  'track-stairway-to-heaven': Availability.downloading,
  // Fade to Black (Metallica, Ride the Lightning): descargando, pedida solo
  // por marta (demuestra la proyección de privacidad de `D-83`).
  'track-fade-to-black': Availability.downloading,
  // The Song Remains the Same (Led Zeppelin, Houses of the Holy): matching.
  'track-the-song-remains-the-same': Availability.matching,
};

Availability _globalAvailabilityOf(String trackId) =>
    _specialAvailability[trackId] ?? Availability.available;

/// Ficha técnica honesta y determinista, derivada solo de la duración: el
/// mismo id/duración siempre produce el mismo `AudioFormatInfo`. Solo se usa
/// para pistas cuyo estado global es `available` (`m0-client-architecture.md`
/// §7): una pista sin audio no tiene ficha técnica.
AudioFormatInfo _formatFor(Duration duration) {
  const int bitrateKbps = 320;
  const int sampleRateHz = 44100;
  const int channels = 2;
  final int fileSizeBytes = duration.inSeconds * bitrateKbps * 1000 ~/ 8;
  return AudioFormatInfo(
    codec: 'MP3',
    bitrateKbps: bitrateKbps,
    sampleRateHz: sampleRateHz,
    channels: channels,
    container: 'mp3',
    fileSizeBytes: fileSizeBytes,
  );
}

// ---------------------------------------------------------------------
// Semillas de álbumes y pistas: 5 artistas, 12 álbumes (incluye 1 single y
// 1 EP), 76 pistas en total.
// ---------------------------------------------------------------------

const List<_AlbumSeed> _albumSeeds = <_AlbumSeed>[
  _AlbumSeed(
    id: 'album-acdc-back-in-black',
    title: 'Back in Black',
    year: 1980,
    kind: AlbumKind.album,
    artistId: 'artist-acdc',
    artistName: 'AC/DC',
    hasArtwork: true,
    tracks: <_TrackSeed>[
      _TrackSeed('track-hells-bells', 'Hells Bells', 5, 12),
      _TrackSeed('track-shoot-to-thrill', 'Shoot to Thrill', 5, 17),
      _TrackSeed(
        'track-what-do-you-do-for-money-honey',
        'What Do You Do for Money Honey',
        3,
        35,
      ),
      _TrackSeed(
        'track-given-the-dog-a-bone',
        'Given the Dog a Bone',
        3,
        31,
      ),
      _TrackSeed(
        'track-let-me-put-my-love-into-you',
        'Let Me Put My Love Into You',
        4,
        15,
      ),
      _TrackSeed('track-back-in-black', 'Back in Black', 4, 15),
      _TrackSeed(
        'track-you-shook-me-all-night-long',
        'You Shook Me All Night Long',
        3,
        30,
      ),
      _TrackSeed('track-have-a-drink-on-me', 'Have a Drink on Me', 3, 57),
    ],
  ),
  _AlbumSeed(
    id: 'album-acdc-razors-edge',
    title: "The Razor's Edge",
    year: 1990,
    kind: AlbumKind.album,
    artistId: 'artist-acdc',
    artistName: 'AC/DC',
    hasArtwork: true,
    tracks: <_TrackSeed>[
      _TrackSeed('track-thunder', 'Thunderstruck', 4, 52),
      _TrackSeed('track-fire-your-guns', 'Fire Your Guns', 3, 16),
      _TrackSeed('track-moneytalks', 'Moneytalks', 3, 56),
      _TrackSeed('track-the-razors-edge', "The Razor's Edge", 5, 20),
      _TrackSeed(
        'track-mistress-for-christmas',
        'Mistress for Christmas',
        3,
        26,
      ),
      _TrackSeed('track-rock-your-heart-out', 'Rock Your Heart Out', 3, 22),
      _TrackSeed('track-are-you-ready', 'Are You Ready', 4, 36),
      _TrackSeed(
        'track-got-you-by-the-balls',
        'Got You by the Balls',
        4,
        41,
      ),
    ],
  ),
  _AlbumSeed(
    id: 'album-acdc-live-river-plate',
    title: 'Live at River Plate',
    year: 2012,
    kind: AlbumKind.ep,
    artistId: 'artist-acdc',
    artistName: 'AC/DC',
    // Sin artwork a propósito: fuente de baja calidad para un EP en vivo.
    hasArtwork: false,
    tracks: <_TrackSeed>[
      _TrackSeed(
        'track-rock-n-roll-train-live',
        'Rock N Roll Train (Live)',
        5,
        20,
      ),
      _TrackSeed(
        'track-hell-aint-a-bad-place-to-be-live',
        "Hell Ain't a Bad Place to Be (Live)",
        4,
        10,
      ),
      _TrackSeed(
        'track-shot-down-in-flames-live',
        'Shot Down in Flames (Live)',
        3,
        40,
      ),
      _TrackSeed(
        'track-thunderstruck-live',
        'Thunderstruck (Live)',
        5,
        2,
      ),
    ],
  ),
  _AlbumSeed(
    id: 'album-metallica-master-of-puppets',
    title: 'Master of Puppets',
    year: 1986,
    kind: AlbumKind.album,
    artistId: 'artist-metallica',
    artistName: 'Metallica',
    hasArtwork: true,
    tracks: <_TrackSeed>[
      _TrackSeed('track-battery', 'Battery', 5, 12),
      _TrackSeed('track-master-of-puppets', 'Master of Puppets', 8, 35),
      _TrackSeed(
        'track-the-thing-that-should-not-be',
        'The Thing That Should Not Be',
        6,
        35,
      ),
      _TrackSeed(
        'track-welcome-home-sanitarium',
        'Welcome Home (Sanitarium)',
        6,
        27,
      ),
      _TrackSeed('track-disposable-heroes', 'Disposable Heroes', 8, 16),
      _TrackSeed('track-leper-messiah', 'Leper Messiah', 5, 39),
      _TrackSeed('track-orion', 'Orion', 8, 26),
      _TrackSeed('track-damage-inc', 'Damage, Inc.', 5, 32),
    ],
  ),
  _AlbumSeed(
    id: 'album-metallica-ride-the-lightning',
    title: 'Ride the Lightning',
    year: 1984,
    kind: AlbumKind.album,
    artistId: 'artist-metallica',
    artistName: 'Metallica',
    hasArtwork: true,
    tracks: <_TrackSeed>[
      _TrackSeed('track-fight-fire-with-fire', 'Fight Fire with Fire', 4, 44),
      _TrackSeed('track-ride-the-lightning', 'Ride the Lightning', 6, 37),
      _TrackSeed(
        'track-for-whom-the-bell-tolls',
        'For Whom the Bell Tolls',
        5,
        9,
      ),
      _TrackSeed('track-fade-to-black', 'Fade to Black', 6, 57),
      _TrackSeed('track-trapped-under-ice', 'Trapped Under Ice', 4, 3),
      _TrackSeed('track-escape', 'Escape', 4, 24),
      _TrackSeed('track-creeping-death', 'Creeping Death', 6, 36),
      _TrackSeed('track-the-call-of-ktulu', 'The Call of Ktulu', 8, 53),
    ],
  ),
  _AlbumSeed(
    id: 'album-gnr-appetite-for-destruction',
    title: 'Appetite for Destruction',
    year: 1987,
    kind: AlbumKind.album,
    artistId: 'artist-gnr',
    artistName: "Guns N' Roses",
    hasArtwork: true,
    tracks: <_TrackSeed>[
      _TrackSeed('track-welcome', 'Welcome to the Jungle', 4, 34),
      _TrackSeed('track-its-so-easy', "It's So Easy", 3, 23),
      _TrackSeed('track-nightrain', 'Nightrain', 4, 28),
      _TrackSeed('track-out-ta-get-me', 'Out ta Get Me', 4, 20),
      _TrackSeed('track-mr-brownstone', 'Mr. Brownstone', 3, 49),
      _TrackSeed('track-paradise-city', 'Paradise City', 6, 46),
      _TrackSeed('track-my-michelle', 'My Michelle', 3, 39),
      _TrackSeed('track-sweet-child-o-mine', "Sweet Child O' Mine", 5, 56),
    ],
  ),
  _AlbumSeed(
    id: 'single-gnr-november-rain',
    title: 'November Rain',
    year: 1992,
    kind: AlbumKind.single,
    artistId: 'artist-gnr',
    artistName: "Guns N' Roses",
    // Sin artwork a propósito: single reeditado sin carátula digitalizada.
    hasArtwork: false,
    tracks: <_TrackSeed>[
      _TrackSeed('track-november-rain', 'November Rain', 8, 57),
    ],
  ),
  _AlbumSeed(
    id: 'album-ledzep-iv',
    title: 'Led Zeppelin IV',
    year: 1971,
    kind: AlbumKind.album,
    artistId: 'artist-ledzep',
    artistName: 'Led Zeppelin',
    hasArtwork: true,
    tracks: <_TrackSeed>[
      _TrackSeed('track-black-dog', 'Black Dog', 4, 55),
      _TrackSeed('track-rock-and-roll', 'Rock and Roll', 3, 40),
      _TrackSeed(
        'track-the-battle-of-evermore',
        'The Battle of Evermore',
        5,
        52,
      ),
      _TrackSeed('track-stairway-to-heaven', 'Stairway to Heaven', 8, 2),
      _TrackSeed('track-misty-mountain-hop', 'Misty Mountain Hop', 4, 38),
      _TrackSeed('track-four-sticks', 'Four Sticks', 4, 44),
      _TrackSeed('track-going-to-california', 'Going to California', 3, 31),
      _TrackSeed(
        'track-when-the-levee-breaks',
        'When the Levee Breaks',
        7,
        7,
      ),
    ],
  ),
  _AlbumSeed(
    id: 'album-ledzep-houses-of-the-holy',
    title: 'Houses of the Holy',
    year: 1973,
    kind: AlbumKind.album,
    artistId: 'artist-ledzep',
    artistName: 'Led Zeppelin',
    hasArtwork: true,
    tracks: <_TrackSeed>[
      _TrackSeed(
        'track-the-song-remains-the-same',
        'The Song Remains the Same',
        5,
        32,
      ),
      _TrackSeed('track-the-rain-song', 'The Rain Song', 7, 39),
      _TrackSeed(
        'track-over-the-hills-and-far-away',
        'Over the Hills and Far Away',
        4,
        50,
      ),
      _TrackSeed('track-the-crunge', 'The Crunge', 3, 17),
      _TrackSeed('track-dancing-days', 'Dancing Days', 3, 43),
      _TrackSeed('track-dyer-maker', "D'yer Mak'er", 4, 23),
      _TrackSeed('track-no-quarter', 'No Quarter', 7, 0),
      _TrackSeed('track-the-ocean', 'The Ocean', 4, 31),
    ],
  ),
  _AlbumSeed(
    id: 'album-queen-a-night-at-the-opera',
    title: 'A Night at the Opera',
    year: 1975,
    kind: AlbumKind.album,
    artistId: 'artist-queen',
    artistName: 'Queen',
    hasArtwork: true,
    tracks: <_TrackSeed>[
      _TrackSeed('track-death-on-two-legs', 'Death on Two Legs', 3, 43),
      _TrackSeed(
        'track-lazing-on-a-sunday-afternoon',
        'Lazing on a Sunday Afternoon',
        1,
        8,
      ),
      _TrackSeed(
        'track-im-in-love-with-my-car',
        "I'm in Love with My Car",
        3,
        5,
      ),
      _TrackSeed(
        'track-youre-my-best-friend',
        "You're My Best Friend",
        2,
        52,
      ),
      _TrackSeed('track-39', "'39", 3, 29),
      _TrackSeed('track-sweet-lady', 'Sweet Lady', 4, 0),
      _TrackSeed('track-seaside-rendezvous', 'Seaside Rendezvous', 2, 15),
      _TrackSeed('track-rhapsody', 'Bohemian Rhapsody', 5, 55),
    ],
  ),
  _AlbumSeed(
    id: 'album-queen-news-of-the-world',
    title: 'News of the World',
    year: 1977,
    kind: AlbumKind.album,
    artistId: 'artist-queen',
    artistName: 'Queen',
    hasArtwork: true,
    tracks: <_TrackSeed>[
      _TrackSeed('track-we-will-rock-you', 'We Will Rock You', 2, 2),
      _TrackSeed('track-we-are-the-champions', 'We Are the Champions', 2, 59),
      _TrackSeed('track-sheer-heart-attack', 'Sheer Heart Attack', 3, 26),
      _TrackSeed('track-all-dead-all-dead', 'All Dead, All Dead', 3, 11),
    ],
  ),
  _AlbumSeed(
    id: 'album-queen-greatest-hits',
    title: 'Greatest Hits',
    year: 1981,
    kind: AlbumKind.album,
    artistId: 'artist-queen',
    artistName: 'Queen',
    hasArtwork: true,
    tracks: <_TrackSeed>[
      _TrackSeed('track-killer-queen', 'Killer Queen', 3, 0),
      _TrackSeed('track-somebody-to-love', 'Somebody to Love', 4, 56),
      _TrackSeed('track-dont-stop-me-now', "Don't Stop Me Now", 3, 29),
    ],
  ),
];

List<Track> _tracksFor(_AlbumSeed album) {
  return <Track>[
    for (int i = 0; i < album.tracks.length; i++)
      Track(
        id: album.tracks[i].id,
        title: album.tracks[i].title,
        artistId: album.artistId,
        artistName: album.artistName,
        albumId: album.id,
        albumName: album.title,
        duration: album.tracks[i].duration,
        artworkId: album.artworkId,
        isLiked: false,
        trackNumber: i + 1,
        isExplicit: false,
        format: _globalAvailabilityOf(album.tracks[i].id) ==
                Availability.available
            ? _formatFor(album.tracks[i].duration)
            : null,
      ),
  ];
}

/// Construye la lista de pistas del catálogo. Función pura: mismo resultado
/// en cada llamada (`mock_determinism_test.dart` la invoca dos veces).
List<Track> buildCatalogTracks() => <Track>[
      for (final _AlbumSeed album in _albumSeeds) ..._tracksFor(album),
    ];

/// Construye la lista de álbumes del catálogo. Función pura.
List<Album> buildCatalogAlbums() => <Album>[
      for (final _AlbumSeed album in _albumSeeds)
        Album(
          id: album.id,
          title: album.title,
          artistId: album.artistId,
          artistName: album.artistName,
          year: album.year,
          artworkId: album.artworkId,
          trackIds: <String>[
            for (final _TrackSeed track in album.tracks) track.id,
          ],
          isSavedByUser: false,
          kind: album.kind,
        ),
    ];

/// Construye la lista de artistas del catálogo. Función pura.
///
/// `similarArtistIds` de cada artista apunta a los otros cuatro, tal y como
/// pide la especificación ("apuntando a los otros"). `monthlyListeners`
/// queda siempre en `null`: el mock no puede darlo de forma fiable.
List<Artist> buildCatalogArtists() => const <Artist>[
      Artist(
        id: 'artist-acdc',
        name: 'AC/DC',
        artworkId: 'art-artist-acdc',
        isFollowedByUser: false,
        albumIds: <String>[
          'album-acdc-back-in-black',
          'album-acdc-razors-edge',
          'album-acdc-live-river-plate',
        ],
        topTrackIds: <String>[
          'track-thunder',
          'track-back-in-black',
          'track-you-shook-me-all-night-long',
          'track-hells-bells',
          'track-shoot-to-thrill',
        ],
        similarArtistIds: <String>[
          'artist-metallica',
          'artist-gnr',
          'artist-ledzep',
          'artist-queen',
        ],
        monthlyListeners: null,
      ),
      Artist(
        id: 'artist-metallica',
        name: 'Metallica',
        artworkId: 'art-artist-metallica',
        isFollowedByUser: false,
        albumIds: <String>[
          'album-metallica-master-of-puppets',
          'album-metallica-ride-the-lightning',
        ],
        topTrackIds: <String>[
          'track-master-of-puppets',
          'track-fade-to-black',
          'track-battery',
          'track-ride-the-lightning',
          'track-creeping-death',
        ],
        similarArtistIds: <String>[
          'artist-acdc',
          'artist-gnr',
          'artist-ledzep',
          'artist-queen',
        ],
        monthlyListeners: null,
      ),
      Artist(
        id: 'artist-gnr',
        name: "Guns N' Roses",
        artworkId: 'art-artist-gnr',
        isFollowedByUser: false,
        albumIds: <String>[
          'album-gnr-appetite-for-destruction',
          'single-gnr-november-rain',
        ],
        topTrackIds: <String>[
          'track-welcome',
          'track-sweet-child-o-mine',
          'track-paradise-city',
          'track-november-rain',
          'track-nightrain',
        ],
        similarArtistIds: <String>[
          'artist-acdc',
          'artist-metallica',
          'artist-ledzep',
          'artist-queen',
        ],
        monthlyListeners: null,
      ),
      Artist(
        id: 'artist-ledzep',
        name: 'Led Zeppelin',
        // Sin artwork a propósito: no hay foto de artista con licencia clara.
        artworkId: 'art-artist-ledzep',
        isFollowedByUser: false,
        albumIds: <String>[
          'album-ledzep-iv',
          'album-ledzep-houses-of-the-holy',
        ],
        topTrackIds: <String>[
          'track-stairway-to-heaven',
          'track-black-dog',
          'track-the-song-remains-the-same',
          'track-going-to-california',
          'track-when-the-levee-breaks',
        ],
        similarArtistIds: <String>[
          'artist-acdc',
          'artist-metallica',
          'artist-gnr',
          'artist-queen',
        ],
        monthlyListeners: null,
      ),
      Artist(
        id: 'artist-queen',
        name: 'Queen',
        artworkId: 'art-artist-queen',
        isFollowedByUser: false,
        albumIds: <String>[
          'album-queen-a-night-at-the-opera',
          'album-queen-news-of-the-world',
          'album-queen-greatest-hits',
        ],
        topTrackIds: <String>[
          'track-rhapsody',
          'track-we-will-rock-you',
          'track-we-are-the-champions',
          'track-somebody-to-love',
          'track-killer-queen',
        ],
        similarArtistIds: <String>[
          'artist-acdc',
          'artist-metallica',
          'artist-gnr',
          'artist-ledzep',
        ],
        monthlyListeners: null,
      ),
    ];

/// Construye el mapa de disponibilidad **global** por pista. Función pura:
/// el resto de pistas no listadas en `_specialAvailability` es `available`.
Map<String, Availability> buildInitialGlobalAvailability() =>
    <String, Availability>{
      for (final Track track in buildCatalogTracks())
        track.id: _globalAvailabilityOf(track.id),
    };

final List<Track> catalogTracks = buildCatalogTracks();
final List<Album> catalogAlbums = buildCatalogAlbums();
final List<Artist> catalogArtists = buildCatalogArtists();
final Map<String, Availability> initialGlobalAvailability =
    buildInitialGlobalAvailability();

// ---------------------------------------------------------------------
// Solicitantes por pista (`D-83` §1): alimenta `projectAvailabilityForUser`.
// Las pistas que no aparecen aquí no tienen solicitantes (nadie las ha
// pedido todavía, coherente con `notAvailable`/`available`).
// ---------------------------------------------------------------------

final Map<String, Set<String>> requestersByTrackId = <String, Set<String>>{
  'track-welcome': <String>{'joel'},
  'track-rhapsody': <String>{'joel'},
  'track-master-of-puppets': <String>{'joel'},
  // Pedida por joel: es la descarga con progreso vivo que ve el propio
  // usuario.
  'track-stairway-to-heaven': <String>{'joel'},
  // Pedida SOLO por marta: joel debe verla como `notAvailable` hasta que la
  // pida él mismo (proyección de privacidad de `D-83`).
  'track-fade-to-black': <String>{'marta'},
  'track-the-song-remains-the-same': <String>{'joel'},
};

/// Progreso de descarga inicial para las pistas en `downloading`. Los demás
/// estados no llevan progreso: el cliente no inventa un dato que el mock no
/// da.
final Map<String, DownloadProgress> initialDownloadProgressByTrackId =
    <String, DownloadProgress>{
  'track-stairway-to-heaven': const DownloadProgress(
    percent: 0.42,
    downloadedBytes: 4200000,
    totalBytes: 10000000,
    bytesPerSecond: 512000,
    etaSeconds: 11,
  ),
  'track-fade-to-black': const DownloadProgress(
    percent: 0.18,
    downloadedBytes: 1900000,
    totalBytes: 10500000,
    bytesPerSecond: 380000,
    etaSeconds: 23,
  ),
};

/// Candidatos de coincidencia para la única pista en `needsPick`
/// ("Master of Puppets", Metallica). Confianza alta/media/baja, nunca un
/// porcentaje (`D-33`).
final Map<String, List<MatchCandidate>> matchCandidatesByTrackId =
    <String, List<MatchCandidate>>{
  'track-master-of-puppets': const <MatchCandidate>[
    MatchCandidate(
      id: 'candidate-mop-1',
      title: 'Master of Puppets',
      artist: 'Metallica',
      album: 'Master of Puppets',
      durationSeconds: 515,
      confidence: MatchConfidence.high,
    ),
    MatchCandidate(
      id: 'candidate-mop-2',
      title: 'Master of Puppets (Remastered)',
      artist: 'Metallica',
      album: 'Master of Puppets (Remastered 2017)',
      durationSeconds: 517,
      confidence: MatchConfidence.medium,
    ),
    MatchCandidate(
      id: 'candidate-mop-3',
      title: 'Master of Puppets (Live)',
      artist: 'Metallica',
      album: 'S&M',
      durationSeconds: 540,
      confidence: MatchConfidence.low,
    ),
  ],
};

// ---------------------------------------------------------------------
// Lista de demostración que mezcla los siete estados de `Availability` a
// la vez (`m0-client-architecture.md` §7: "debe existir al menos una lista
// que mezcle los siete estados a la vez"). No es un álbum ni una playlist
// real del catálogo: es una selección transversal de pistas de varios
// artistas para que el owner valide de un vistazo los siete estados.
// Usa el estado GLOBAL de cada pista (no la proyección por usuario): quien
// construya un `TrackList` a partir de esto para la sesión de `joel` debe
// aplicar `projectAvailabilityForUser` él mismo si quiere ver la privacidad
// de `D-83` en acción.
// ---------------------------------------------------------------------

const String mixedStateAlbumId = 'demo-mixed-states';

const List<String> mixedStateTrackIds = <String>[
  'track-thunder', // notAvailable
  'track-welcome', // queued
  'track-rhapsody', // failed
  'track-master-of-puppets', // needsPick
  'track-stairway-to-heaven', // downloading (joel)
  'track-fade-to-black', // downloading (solo marta)
  'track-the-song-remains-the-same', // matching
  'track-back-in-black', // available
];

// ---------------------------------------------------------------------
// Artwork. Al menos 3 elementos del catálogo (1 artista, 2 álbumes) se
// dejan sin entrada a propósito para poder ver el fallback de iniciales
// (`D-41`). `intentionallyMissingArtworkIds` documenta cuáles son, para que
// `mock_integrity_test.dart` los distinga de una referencia rota real.
// ---------------------------------------------------------------------

const Set<String> intentionallyMissingArtworkIds = <String>{
  'art-artist-ledzep',
  'art-album-acdc-live-river-plate',
  'art-single-gnr-november-rain',
};

/// Rutas de referencia local. Todavía no hay ningún fichero de imagen
/// empaquetado (`pubspec.yaml` no declara `assets/` de carátulas): son solo
/// datos de marcador de posición para que la UI tenga algo que resolver el
/// día que exista un pipeline real de artwork. Hasta entonces, `D-41` hace
/// que la ausencia de un asset real caiga igualmente al fallback de
/// iniciales, así que estas rutas no bloquean nada de M0.
final Map<String, Artwork> artworkById = <String, Artwork>{
  for (final _AlbumSeed album in _albumSeeds)
    if (album.hasArtwork)
      album.artworkId: Artwork(
        id: album.artworkId,
        localReference: 'assets/images/covers/${album.id}.png',
        mimeType: 'image/png',
        width: 640,
        height: 640,
        placeholderGradient: _coverPalette[album.id]?.$1,
        placeholderInitials: _coverPalette[album.id]?.$2,
      ),
  for (final Artist artist in catalogArtists)
    if (!intentionallyMissingArtworkIds.contains(artist.artworkId))
      artist.artworkId: Artwork(
        id: artist.artworkId,
        localReference: 'assets/images/artists/${artist.id}.png',
        mimeType: 'image/png',
        width: 640,
        height: 640,
        placeholderGradient: _coverPalette[artist.id]?.$1,
        placeholderInitials: _coverPalette[artist.id]?.$2,
      ),
};

/// Degradado e iniciales de cada portada, siguiendo el prototipo
/// (`const G` y `CAT`, M:L880-901): cada artista tiene su degradado, y las
/// iniciales de una pista son **las de su álbum**, no las de la canción.
/// Thunderstruck enseña "RE" porque es de *The Razor's Edge*.
///
/// Las claves son las de `AppGradients.cover`. Los álbumes que no están en el
/// prototipo siguen la regla del artista.
const Map<String, (String, String)> _coverPalette = <String, (String, String)>{
  'artist-acdc': ('thunder', 'AC'),
  'album-acdc-back-in-black': ('black', 'BB'),
  'album-acdc-razors-edge': ('thunder', 'RE'),
  'artist-metallica': ('puppets', 'MT'),
  'album-metallica-master-of-puppets': ('puppets', 'MP'),
  'album-metallica-ride-the-lightning': ('puppets', 'RL'),
  'artist-gnr': ('gnr', 'GR'),
  'album-gnr-appetite-for-destruction': ('gnr', 'AD'),
  'artist-ledzep': ('zep', 'LZ'),
  'album-ledzep-iv': ('zep', 'IV'),
  'album-ledzep-houses-of-the-holy': ('zep', 'HH'),
  'artist-queen': ('queen', 'QU'),
  'album-queen-a-night-at-the-opera': ('queen', 'NO'),
  'album-queen-news-of-the-world': ('queen', 'NW'),
  'album-queen-greatest-hits': ('queen', 'GH'),
};

/// Degradado de las playlists y mixes, igual que en el prototipo: Gym y los
/// Daily Mix con el degradado de marca, Rock Classics con el de Metallica y
/// Late Night con el nocturno.
String coverGradientForList(String listId) {
  if (listId.contains('rock-classics')) {
    return 'puppets';
  }
  if (listId.contains('late-night') ||
      listId.contains('radio') ||
      listId.contains('deep')) {
    return 'night';
  }
  if (listId.contains('discovery')) {
    return 'zep';
  }
  return 'mix';
}

// ---------------------------------------------------------------------
// Tiles de Browse (generos/categorias) y busquedas recientes, para la
// pantalla de busqueda. El modelo vive en `domain/library.dart`.
// ---------------------------------------------------------------------

const List<BrowseTile> browseTiles = <BrowseTile>[
  BrowseTile(id: 'genre-rock', title: 'Rock'),
  BrowseTile(id: 'genre-metal', title: 'Metal'),
  BrowseTile(id: 'genre-classic-rock', title: 'Classic Rock'),
  BrowseTile(id: 'genre-hard-rock', title: 'Hard Rock'),
  BrowseTile(id: 'genre-live-albums', title: 'Live Albums'),
  BrowseTile(id: 'genre-stadium-anthems', title: 'Stadium Anthems'),
];

const List<String> recentSearchQueries = <String>[
  'thunderstruck',
  'queen',
  'welcome to the jungle',
  'led zeppelin iv',
];

/// Índice de pista por id, para consultas puntuales sin recorrer la lista.
final Map<String, Track> _trackIndex = <String, Track>{
  for (final Track track in catalogTracks) track.id: track,
};

/// Id de artwork de una pista, o `null` si la pista no existe o su artwork es
/// uno de los ausentes a propósito (`intentionallyMissingArtworkIds`), caso en
/// el que quien lo pinte debe caer al fallback de iniciales (`D-41`).
String? artworkIdOfTrack(String trackId) {
  final String? artworkId = _trackIndex[trackId]?.artworkId;
  if (artworkId == null || !artworkById.containsKey(artworkId)) {
    return null;
  }
  return artworkId;
}
