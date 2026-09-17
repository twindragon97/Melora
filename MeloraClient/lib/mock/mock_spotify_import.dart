/// Datos de demostración del flujo de importación de Spotify (`D-30`,
/// `D-31`).
library;

import '../domain/spotify_import.dart';

/// URL de ejemplo pegada por el usuario en la pantalla de importación.
const String sampleSpotifyPlaylistUrl =
    'https://open.spotify.com/playlist/37i9dQZF1DX82Gpe9CVsdC';

/// Vista previa de la playlist antes de cruzarla con el catálogo: son solo
/// título y artista tal y como los reporta Spotify (`SpotifyImportTrackPreview`
/// no es un `Track` de dominio todavía).
const SpotifyImportPreview sampleImportPreview = SpotifyImportPreview(
  sourceUrl: sampleSpotifyPlaylistUrl,
  playlistName: "90's Rock Anthems",
  ownerName: 'spotify_user_jr',
  trackCount: 20,
  tracks: <SpotifyImportTrackPreview>[
    // Coinciden con títulos ya presentes en el catálogo mock: se resuelven
    // como "already present" o "downloaded" en el resumen.
    SpotifyImportTrackPreview(
      title: 'Thunderstruck',
      artistName: 'AC/DC',
    ),
    SpotifyImportTrackPreview(
      title: "Sweet Child O' Mine",
      artistName: "Guns N' Roses",
    ),
    SpotifyImportTrackPreview(
      title: 'Stairway to Heaven',
      artistName: 'Led Zeppelin',
    ),
    SpotifyImportTrackPreview(
      title: 'Bohemian Rhapsody',
      artistName: 'Queen',
    ),
    SpotifyImportTrackPreview(
      title: 'Master of Puppets',
      artistName: 'Metallica',
    ),
    SpotifyImportTrackPreview(
      title: 'Welcome to the Jungle',
      artistName: "Guns N' Roses",
    ),
    SpotifyImportTrackPreview(
      title: 'Back in Black',
      artistName: 'AC/DC',
    ),
    SpotifyImportTrackPreview(
      title: 'Paradise City',
      artistName: "Guns N' Roses",
    ),
    SpotifyImportTrackPreview(
      title: 'Black Dog',
      artistName: 'Led Zeppelin',
    ),
    SpotifyImportTrackPreview(
      title: 'Fade to Black',
      artistName: 'Metallica',
    ),
    SpotifyImportTrackPreview(
      title: 'We Will Rock You',
      artistName: 'Queen',
    ),
    SpotifyImportTrackPreview(
      title: 'November Rain',
      artistName: "Guns N' Roses",
    ),
    // No coinciden con nada del catálogo mock: se resuelven como
    // "pending", "needsPick" o "failed" en el resumen con fallos.
    SpotifyImportTrackPreview(
      title: 'Crossroads Reprise',
      artistName: 'Sundown Riders',
    ),
    SpotifyImportTrackPreview(
      title: 'Electric Avenue Blues',
      artistName: 'The Voltage',
    ),
    SpotifyImportTrackPreview(
      title: 'Concrete Skyline',
      artistName: 'Northbound',
    ),
    SpotifyImportTrackPreview(
      title: 'Ashes and Amplifiers',
      artistName: 'Rustbelt Choir',
    ),
    SpotifyImportTrackPreview(
      title: 'Midnight Freight',
      artistName: 'The Long Haul',
    ),
    SpotifyImportTrackPreview(
      title: 'Gravel Road Serenade',
      artistName: 'Sundown Riders',
    ),
    SpotifyImportTrackPreview(
      title: 'Static and Steel',
      artistName: 'The Voltage',
    ),
    SpotifyImportTrackPreview(
      title: 'Last Call at the Junction',
      artistName: 'Northbound',
    ),
  ],
);

/// Resumen de una importación correcta: todo lo encontrado se resuelve
/// entre descargado y ya presente en el catálogo.
const SpotifyImportSummary successfulImportSummary = SpotifyImportSummary(
  found: 20,
  downloaded: 14,
  alreadyPresent: 6,
  pending: 0,
  needsPick: 0,
  failed: 0,
);

/// Resumen de una importación con fallos: incluye pistas en `needsPick` y
/// pistas que fallaron del todo.
const SpotifyImportSummary partialImportSummaryWithFailures =
    SpotifyImportSummary(
  found: 20,
  downloaded: 9,
  alreadyPresent: 4,
  pending: 2,
  needsPick: 3,
  failed: 2,
);
