// Inicio sin exigir Last.fm: los mixes salen con o sin vínculo, y sin mixes ni
// vínculo se explica qué hace falta; vincular Last.fm es solo una opción y solo
// si la instancia lo tiene.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/mixes_repository.dart';
import 'package:melora_client/data/api/recommendation_providers_repository.dart';
import 'package:melora_client/domain/lastfm.dart';
import 'package:melora_client/features/home/desktop_home_screen.dart';
import 'package:melora_client/features/home/home_screen.dart';
import 'package:melora_client/state/lastfm_controller.dart';
import 'package:melora_client/state/mixes_providers.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/recommendation_providers_provider.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

class _FixedLastFm extends LastFmController {
  _FixedLastFm(this.linkState);

  final LastFmLinkState linkState;

  @override
  LastFmStatus build() => LastFmStatus(
    linkState: linkState,
    readiness: PersonalizationReadiness.insufficient,
  );
}

const RecommendationProvidersResult _withLastFm =
    RecommendationProvidersLoaded(<RecommendationProvider>[
      RecommendationProvider(
        id: RecommendationProviderId.lastfm,
        state: RecommendationProviderState.active,
      ),
    ]);

const RecommendationProvidersResult _listenBrainzOnly =
    RecommendationProvidersLoaded(<RecommendationProvider>[
      RecommendationProvider(
        id: RecommendationProviderId.listenbrainz,
        state: RecommendationProviderState.active,
      ),
    ]);

List<MixSummary> _dailyMix() => <MixSummary>[
  ?MixSummary.tryParse(<String, dynamic>{
    'id': 'a',
    'kind': 'daily',
    'slot': 1,
    'generated_at': '2026-11-03T08:00:00Z',
    'item_count': 30,
    'artist_names': <String>['Nova Reyes', 'Kai Moon', 'Ada'],
    'artwork': <Map<String, dynamic>>[],
  }),
];

Future<void> _pump(
  WidgetTester tester, {
  required MeloraShell shell,
  required LastFmLinkState linkState,
  required List<MixSummary> mixes,
  required RecommendationProvidersResult providers,
}) async {
  tester.view.physicalSize = shell == MeloraShell.mobile
      ? const Size(412, 4000)
      : const Size(1400, 4000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    ProviderScope(
      retry: (_, _) => null,
      overrides: [
        platformOverrideProvider.overrideWithValue(shell),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        lastFmControllerProvider.overrideWith(() => _FixedLastFm(linkState)),
        mixesProvider.overrideWith((Ref ref) async => mixes),
        recommendationProvidersProvider.overrideWith(
          (Ref ref) async => providers,
        ),
      ],
      child: MaterialApp(
        theme: shell == MeloraShell.mobile
            ? MeloraTheme.mobile()
            : MeloraTheme.desktop(),
        home: Scaffold(
          body: shell == MeloraShell.mobile
              ? const HomeScreen()
              : const DesktopHomeScreen(),
        ),
      ),
    ),
  );
  await tester.pumpAndSettle();
}

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    group('Inicio ${shell.name}', () {
      testWidgets('sin Last.fm y con mixes: mixes, sin pedir vincular', (
        WidgetTester tester,
      ) async {
        await _pump(
          tester,
          shell: shell,
          linkState: LastFmLinkState.notLinked,
          mixes: _dailyMix(),
          providers: _withLastFm,
        );
        expect(find.text('Daily Mix 1'), findsOneWidget);
        expect(find.text(AppStrings.homeNoMixesTitle), findsNothing);
        expect(find.text(AppStrings.homePersonalizeTitle), findsNothing);
        expect(find.text(AppStrings.homeLinkLastFmPrompt), findsNothing);
        expect(find.text(AppStrings.homeLinkLastFmButton), findsNothing);
      });

      testWidgets('sin Last.fm y sin mixes: mensaje y Last.fm opcional', (
        WidgetTester tester,
      ) async {
        await _pump(
          tester,
          shell: shell,
          linkState: LastFmLinkState.notLinked,
          mixes: const <MixSummary>[],
          providers: _withLastFm,
        );
        expect(find.text(AppStrings.homeNoMixesTitle), findsOneWidget);
        expect(find.text(AppStrings.homeNoMixesMessage), findsOneWidget);
        expect(find.text(AppStrings.homeLinkLastFmPrompt), findsNothing);
        expect(find.text(AppStrings.homeLinkLastFmButton), findsOneWidget);
      });

      testWidgets('sin mixes y la instancia no tiene Last.fm: sin botón', (
        WidgetTester tester,
      ) async {
        await _pump(
          tester,
          shell: shell,
          linkState: LastFmLinkState.notLinked,
          mixes: const <MixSummary>[],
          providers: _listenBrainzOnly,
        );
        expect(find.text(AppStrings.homeNoMixesTitle), findsOneWidget);
        expect(find.text(AppStrings.homeLinkLastFmButton), findsNothing);
      });

      testWidgets('servidor anterior sin la lista: se ofrece como siempre', (
        WidgetTester tester,
      ) async {
        await _pump(
          tester,
          shell: shell,
          linkState: LastFmLinkState.notLinked,
          mixes: const <MixSummary>[],
          providers: const RecommendationProvidersUnavailable(),
        );
        expect(find.text(AppStrings.homeNoMixesTitle), findsOneWidget);
        expect(find.text(AppStrings.homeLinkLastFmButton), findsOneWidget);
      });

      testWidgets('con Last.fm vinculado y sin mixes: calentando, como hoy', (
        WidgetTester tester,
      ) async {
        await _pump(
          tester,
          shell: shell,
          linkState: LastFmLinkState.linked,
          mixes: const <MixSummary>[],
          providers: _withLastFm,
        );
        expect(find.text(AppStrings.homeWarmingTitle), findsOneWidget);
        expect(find.text(AppStrings.homeNoMixesTitle), findsNothing);
        expect(find.text(AppStrings.homeLinkLastFmButton), findsNothing);
      });
    });
  }
}
