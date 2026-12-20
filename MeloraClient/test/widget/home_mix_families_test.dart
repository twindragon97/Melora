// Filas por familia de mixes en la Home móvil. Los datos pasan por
// `MixSummary.tryParse` con la forma JSON que emite el servidor.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/mixes_repository.dart';
import 'package:melora_client/data/api/recommendation_providers_repository.dart';
import 'package:melora_client/domain/lastfm.dart';
import 'package:melora_client/features/home/home_screen.dart';
import 'package:melora_client/state/lastfm_controller.dart';
import 'package:melora_client/state/mixes_providers.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/recommendation_providers_provider.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

class _LinkedLastFm extends LastFmController {
  @override
  LastFmStatus build() => const LastFmStatus(
    linkState: LastFmLinkState.linked,
    readiness: PersonalizationReadiness.insufficient,
  );
}

Map<String, dynamic> _json({
  required String id,
  required String kind,
  String? title,
  int slot = 0,
  String origin = 'system',
}) => <String, dynamic>{
  'id': id,
  'kind': kind,
  'slot': slot,
  'generated_at': '2026-11-03T08:00:00Z',
  'item_count': 25,
  'artist_names': <String>['AC/DC'],
  'artwork': <Map<String, dynamic>>[],
  'title': title,
  'origin': origin,
  'is_filling': false,
};

Future<void> _pump(WidgetTester tester, List<Map<String, dynamic>> rows) async {
  tester.view.physicalSize = const Size(412, 6000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final List<MixSummary> mixes = <MixSummary>[
    for (final Map<String, dynamic> row in rows) ?MixSummary.tryParse(row),
  ];
  await tester.pumpWidget(
    ProviderScope(
      retry: (_, _) => null,
      overrides: [
        platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        mixesProvider.overrideWith((Ref ref) async => mixes),
        lastFmControllerProvider.overrideWith(_LinkedLastFm.new),
        recommendationProvidersProvider.overrideWith(
          (Ref ref) async => const RecommendationProvidersLoaded(
            <RecommendationProvider>[
              RecommendationProvider(
                id: RecommendationProviderId.lastfm,
                state: RecommendationProviderState.active,
              ),
            ],
          ),
        ),
      ],
      child: MaterialApp(theme: MeloraTheme.mobile(), home: const HomeScreen()),
    ),
  );
  await tester.pumpAndSettle();
}

void main() {
  testWidgets('sin Made for you pero con Artist mixes sale una atribución', (
    WidgetTester tester,
  ) async {
    await _pump(tester, <Map<String, dynamic>>[
      _json(id: 'a', kind: 'artist', title: 'AC/DC Mix'),
    ]);

    expect(find.text(AppStrings.lastFmPoweredBy), findsOneWidget);
  });

  testWidgets('con todas las familias la atribución sale una sola vez', (
    WidgetTester tester,
  ) async {
    await _pump(tester, <Map<String, dynamic>>[
      _json(id: 'd', kind: 'daily', slot: 1, title: 'Riff Engine'),
      _json(id: 'a', kind: 'artist', title: 'AC/DC Mix'),
      _json(id: 'g', kind: 'genre', title: 'Rock Mix'),
      _json(id: 'r', kind: 'radio', title: 'Slow Burn'),
    ]);

    expect(find.text(AppStrings.lastFmPoweredBy), findsOneWidget);
  });

  testWidgets('las filas nuevas viven dentro de la región viva', (
    WidgetTester tester,
  ) async {
    await _pump(tester, <Map<String, dynamic>>[
      _json(id: 'a', kind: 'artist', title: 'AC/DC Mix'),
    ]);

    final Finder region = find.byKey(const ValueKey<String>('madeForYouRegion'));
    expect(
      find.descendant(
        of: region,
        matching: find.text(AppStrings.homeArtistMixes),
      ),
      findsOneWidget,
    );
    expect(tester.getSemantics(region).flagsCollection.isLiveRegion, isTrue);
  });

  testWidgets('las filas salen en orden fijo, sea cual sea el de la lista', (
    WidgetTester tester,
  ) async {
    await _pump(tester, <Map<String, dynamic>>[
      _json(id: 'r', kind: 'radio', title: 'Slow Burn'),
      _json(id: 'g', kind: 'genre', title: 'Rock Mix'),
      _json(id: 'a', kind: 'artist', title: 'AC/DC Mix'),
      _json(id: 'd', kind: 'daily', slot: 1, title: 'Riff Engine'),
    ]);

    final double madeForYou = tester
        .getTopLeft(find.text(AppStrings.homeMadeForYou))
        .dy;
    final double artist = tester
        .getTopLeft(find.text(AppStrings.homeArtistMixes))
        .dy;
    final double genre = tester
        .getTopLeft(find.text(AppStrings.homeGenreMixes))
        .dy;
    final double radio = tester
        .getTopLeft(find.text(AppStrings.homeRecommendedRadios))
        .dy;
    expect(madeForYou, lessThan(artist));
    expect(artist, lessThan(genre));
    expect(genre, lessThan(radio));
    expect(find.text('Slow Burn'), findsOneWidget);
    expect(find.text('RADIO'), findsOneWidget);
  });

  testWidgets('una familia vacía no pinta su fila', (
    WidgetTester tester,
  ) async {
    await _pump(tester, <Map<String, dynamic>>[
      _json(id: 'd', kind: 'daily', slot: 1, title: 'Riff Engine'),
      _json(id: 'r', kind: 'radio', title: 'Slow Burn'),
    ]);

    expect(find.text(AppStrings.homeMadeForYou), findsOneWidget);
    expect(find.text(AppStrings.homeArtistMixes), findsNothing);
    expect(find.text(AppStrings.homeGenreMixes), findsNothing);
    expect(find.text(AppStrings.homeRecommendedRadios), findsOneWidget);
  });

  testWidgets('sin mixes de Made for you las familias salen solas', (
    WidgetTester tester,
  ) async {
    await _pump(tester, <Map<String, dynamic>>[
      _json(id: 'a', kind: 'artist', title: 'AC/DC Mix'),
    ]);

    expect(find.text(AppStrings.homeMadeForYou), findsNothing);
    expect(find.text(AppStrings.homeArtistMixes), findsOneWidget);
    expect(find.text('AC/DC Mix'), findsOneWidget);
  });

  testWidgets('un title null usa la reserva por tipo y slot', (
    WidgetTester tester,
  ) async {
    await _pump(tester, <Map<String, dynamic>>[
      _json(id: 'a', kind: 'artist'),
      _json(id: 'd', kind: 'daily', slot: 2),
    ]);

    expect(find.text('Artist Mix'), findsOneWidget);
    expect(find.text('Daily Mix 2'), findsOneWidget);
  });

  testWidgets('dentro de una familia se conserva el orden de la lista', (
    WidgetTester tester,
  ) async {
    await _pump(tester, <Map<String, dynamic>>[
      _json(id: 'a2', kind: 'artist', title: 'Segundo'),
      _json(id: 'a1', kind: 'artist', title: 'Primero'),
    ]);

    expect(
      tester.getTopLeft(find.text('Segundo')).dx,
      lessThan(tester.getTopLeft(find.text('Primero')).dx),
    );
  });

  testWidgets('una radio onDemand no sale en Recommended radios (R-c8)', (
    WidgetTester tester,
  ) async {
    await _pump(tester, <Map<String, dynamic>>[
      _json(id: 'r1', kind: 'radio', title: 'Slow Burn'),
      _json(id: 'r2', kind: 'radio', title: 'Pedida', origin: 'on_demand'),
    ]);

    expect(find.text(AppStrings.homeRecommendedRadios), findsOneWidget);
    expect(find.text('Slow Burn'), findsOneWidget);
    expect(find.text('Pedida'), findsNothing);
  });
}
