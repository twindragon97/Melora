/// Mixes generados por el sistema: uno por cada `MixStrategy`, de solo
/// lectura (`isReadOnly` por defecto en `domain/mix.dart`).
library;

import 'mock_clock.dart';

import '../domain/mix.dart';

final Mix dailyMix = Mix(
  id: 'mix-daily-1',
  name: 'Riff Engine',
  description: 'AC/DC, Metallica, Zeppelin — built from your week',
  strategy: MixStrategy.daily,
  trackIds: const <String>[
    'track-back-in-black',
    'track-you-shook-me-all-night-long',
    'track-master-of-puppets',
    'track-welcome',
    'track-stairway-to-heaven',
    'track-rhapsody',
    'track-we-will-rock-you',
    'track-paradise-city',
  ],
  generatedAt: MockClock.hoursAgo(6),
);

final Mix discoveryMix = Mix(
  id: 'mix-discovery',
  name: 'Discovery Mix',
  description: 'New-to-you picks based on what you already play.',
  strategy: MixStrategy.discovery,
  trackIds: const <String>[
    'track-fight-fire-with-fire',
    'track-the-battle-of-evermore',
    'track-sheer-heart-attack',
    'track-nightrain',
    'track-escape',
  ],
  generatedAt: MockClock.daysAgo(1),
);

final Mix deepCutsMix = Mix(
  id: 'mix-deep-cuts',
  name: 'Deep Cuts',
  description: 'The tracks that never make the greatest-hits lists.',
  strategy: MixStrategy.deepCuts,
  trackIds: const <String>[
    'track-the-crunge',
    'track-my-michelle',
    'track-all-dead-all-dead',
    'track-mistress-for-christmas',
    'track-disposable-heroes',
  ],
  generatedAt: MockClock.daysAgo(2),
);

final Mix queenArtistMix = Mix(
  id: 'mix-artist-queen',
  name: 'This Is Queen',
  description: 'Deep in the Queen catalogue, start to finish.',
  strategy: MixStrategy.artist,
  trackIds: const <String>[
    'track-rhapsody',
    'track-we-will-rock-you',
    'track-we-are-the-champions',
    'track-somebody-to-love',
    'track-killer-queen',
    'track-39',
  ],
  generatedAt: MockClock.daysAgo(3),
);

final Mix classicRockGenreMix = Mix(
  id: 'mix-genre-classic-rock',
  name: 'Classic Rock Mix',
  description: 'The genre that started it all.',
  strategy: MixStrategy.genre,
  trackIds: const <String>[
    'track-black-dog',
    'track-hells-bells',
    'track-sweet-child-o-mine',
    'track-the-rain-song',
    'track-creeping-death',
  ],
  generatedAt: MockClock.daysAgo(4),
);

final Mix thunderstruckRadioMix = Mix(
  id: 'mix-radio-thunderstruck',
  name: 'Slow Burn',
  description: 'Quieter picks for the evening',
  strategy: MixStrategy.radio,
  trackIds: const <String>[
    'track-thunder',
    'track-back-in-black',
    'track-rock-and-roll',
    'track-fire-your-guns',
    'track-shoot-to-thrill',
  ],
  generatedAt: MockClock.daysAgo(5),
);

/// Uno por cada valor de `MixStrategy`.
final List<Mix> systemMixes = <Mix>[
  dailyMix,
  discoveryMix,
  deepCutsMix,
  queenArtistMix,
  classicRockGenreMix,
  thunderstruckRadioMix,
];
