/// Estado de la integración con Last.fm y scrobbles recientes.
library;

import 'mock_clock.dart';

import '../domain/lastfm.dart';

/// TEXTO PROVISIONAL — NO USAR TAL CUAL EN PRODUCCIÓN NI EN M21.
/// `integration-researcher` debe verificar contra la documentación oficial
/// de Last.fm el texto exacto de atribución que exigen sus términos antes
/// de M21 (`D-50`). Esto no es una frase legal inventada: es un marcador
/// visible a propósito para que la UI de M0 tenga dónde maquetar el bloque
/// de atribución sin fingir que ya está verificado.
const String lastFmAttributionTextProvisional =
    '[PLACEHOLDER] Last.fm attribution — pending verification by '
    'integration-researcher before M21';

const LastFmStatus lastFmStatusNotLinked = LastFmStatus(
  linkState: LastFmLinkState.notLinked,
  readiness: PersonalizationReadiness.insufficient,
);

const LastFmStatus lastFmStatusLinking = LastFmStatus(
  linkState: LastFmLinkState.linking,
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
  linkState: LastFmLinkState.error,
  readiness: PersonalizationReadiness.insufficient,
  errorMessage:
      'Could not verify your Last.fm session. Try linking again.',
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
