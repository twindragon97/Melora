/// Estado de la integración con Last.fm y scrobbles recientes.
library;

import 'mock_clock.dart';

import '../domain/lastfm.dart';

/// Texto de atribución de Last.fm: **vacío a propósito**.
///
/// `D-50` exige la atribución, pero también prohíbe inventar la frase legal:
/// `integration-researcher` tiene que verificar el texto exacto contra la
/// documentación oficial de Last.fm antes de M21. Hasta entonces no hay texto
/// que enseñar, y las pantallas que lo pintan simplemente no dibujan nada.
///
/// Antes esto era un marcador visible (`[PLACEHOLDER] …`), y acabó saliendo en
/// pantalla; el owner lo detectó en su revisión del 2026-09-17. Una nota para
/// el equipo nunca debe llegar a la interfaz.
const String? lastFmAttributionTextProvisional = null;

const LastFmStatus lastFmStatusNotLinked = LastFmStatus(
  linkState: LastFmLinkState.notLinked,
  readiness: PersonalizationReadiness.insufficient,
);

const LastFmStatus lastFmStatusLinking = LastFmStatus(
  linkState: LastFmLinkState.pending,
  readiness: PersonalizationReadiness.insufficient,
);

const LastFmStatus lastFmStatusLinkedReady = LastFmStatus(
  linkState: LastFmLinkState.linked,
  username: 'joelrocks99',
  readiness: PersonalizationReadiness.ready,
  attributionText: lastFmAttributionTextProvisional,
);

const LastFmStatus lastFmStatusLinkedWarming = LastFmStatus(
  linkState: LastFmLinkState.linked,
  username: 'joelrocks99',
  readiness: PersonalizationReadiness.warming,
  attributionText: lastFmAttributionTextProvisional,
);

const LastFmStatus lastFmStatusLinkedInsufficient = LastFmStatus(
  linkState: LastFmLinkState.linked,
  username: 'joelrocks99',
  readiness: PersonalizationReadiness.insufficient,
  attributionText: lastFmAttributionTextProvisional,
);

const LastFmStatus lastFmStatusError = LastFmStatus(
  linkState: LastFmLinkState.authError,
  readiness: PersonalizationReadiness.insufficient,
  errorMessage: 'Could not verify your Last.fm session. Try linking again.',
);

/// Todas las combinaciones que la UI debe poder mostrar.
final List<LastFmStatus> lastFmStatusesByScenario = <LastFmStatus>[
  lastFmStatusNotLinked,
  lastFmStatusLinking,
  lastFmStatusLinkedReady,
  lastFmStatusLinkedWarming,
  lastFmStatusLinkedInsufficient,
  lastFmStatusError,
];

/// "Recently scrobbled" para la cuenta vinculada.
final List<Scrobble> recentlyScrobbled = <Scrobble>[
  Scrobble(
    trackTitle: 'Back in Black',
    artistName: 'AC/DC',
    artworkId: 'art-album-acdc-back-in-black',
    scrobbledAt: MockClock.minutesAgo(18),
  ),
  Scrobble(
    trackTitle: 'You Shook Me All Night Long',
    artistName: 'AC/DC',
    artworkId: 'art-album-acdc-back-in-black',
    scrobbledAt: MockClock.minutesAgo(24),
  ),
  Scrobble(
    trackTitle: 'We Will Rock You',
    artistName: 'Queen',
    artworkId: 'art-album-queen-news-of-the-world',
    scrobbledAt: MockClock.hoursAgo(5),
  ),
  Scrobble(
    trackTitle: 'We Are the Champions',
    artistName: 'Queen',
    artworkId: 'art-album-queen-news-of-the-world',
    scrobbledAt: MockClock.hoursAgo(5),
  ),
  Scrobble(
    trackTitle: 'Black Dog',
    artistName: 'Led Zeppelin',
    // Sin `artworkId`: Last.fm no siempre devuelve carátula en el scrobble.
    scrobbledAt: MockClock.daysAgo(1),
  ),
  Scrobble(
    trackTitle: 'Battery',
    artistName: 'Metallica',
    artworkId: 'art-album-metallica-master-of-puppets',
    scrobbledAt: MockClock.daysAgo(3),
  ),
];
