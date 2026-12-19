// Inicio sin exigir Last.fm: los mixes salen con o sin vínculo, y sin mixes ni
// vínculo se explica qué hace falta; vincular Last.fm es solo una opción y solo
// si la instancia lo tiene.
library;

import 'dart:async';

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
  RecommendationProvidersResult? providers,
  Completer<RecommendationProvidersResult>? pendingProviders,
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
          (Ref ref) => pendingProviders?.future ?? Future.value(providers!),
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
  if (pendingProviders != null) {
    await tester.pump();
    await tester.pump();
  } else {
    await tester.pumpAndSettle();
  }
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
        expect(find.text(AppStrings.homeLinkLastFmPrompt), findsNothing);
      });

      testWidgets('servidor anterior (404): la tarjeta de siempre', (
        WidgetTester tester,
      ) async {
        await _pump(
          tester,
          shell: shell,
          linkState: LastFmLinkState.notLinked,
          mixes: const <MixSummary>[],
          providers: const RecommendationProvidersNotSupported(),
        );
        expect(find.text(AppStrings.homePersonalizeTitle), findsOneWidget);
        expect(find.text(AppStrings.homeLinkLastFmPrompt), findsOneWidget);
        expect(find.text(AppStrings.homeLinkLastFmButton), findsOneWidget);
        expect(find.text(AppStrings.homeNoMixesTitle), findsNothing);
        expect(find.text(AppStrings.homeNoMixesMessage), findsNothing);
      });

      testWidgets('servidor anterior sin Last.fm configurado: sin botón', (
        WidgetTester tester,
      ) async {
        await _pump(
          tester,
          shell: shell,
          linkState: LastFmLinkState.notConfigured,
          mixes: const <MixSummary>[],
          providers: const RecommendationProvidersNotSupported(),
        );
        expect(find.text(AppStrings.homeGreetingTitle('')), findsOneWidget);
        expect(find.text(AppStrings.homeNoServiceTitle), findsOneWidget);
        expect(find.text(AppStrings.homeNoServiceMessage), findsOneWidget);
        expect(find.text(AppStrings.homePersonalizeTitle), findsNothing);
        expect(find.text(AppStrings.homeLinkLastFmPrompt), findsNothing);
        expect(find.text(AppStrings.homeLinkLastFmButton), findsNothing);
      });

      testWidgets('un fallo de la lista (503) no ofrece Last.fm ni explica', (
        WidgetTester tester,
      ) async {
        await _pump(
          tester,
          shell: shell,
          linkState: LastFmLinkState.notLinked,
          mixes: const <MixSummary>[],
          providers: const RecommendationProvidersUnavailable(),
        );
        expect(find.text(AppStrings.homeGreetingTitle('')), findsOneWidget);
        expect(find.text(AppStrings.homeLinkLastFmButton), findsNothing);
        expect(find.text(AppStrings.homePersonalizeTitle), findsNothing);
        expect(find.text(AppStrings.homeNoMixesTitle), findsNothing);
        expect(find.text(AppStrings.homeNoServiceTitle), findsNothing);
      });

      testWidgets('mientras la lista carga no se afirma nada', (
        WidgetTester tester,
      ) async {
        final Completer<RecommendationProvidersResult> pending =
            Completer<RecommendationProvidersResult>();
        await _pump(
          tester,
          shell: shell,
          linkState: LastFmLinkState.notLinked,
          mixes: const <MixSummary>[],
          pendingProviders: pending,
        );
        expect(find.text(AppStrings.homeGreetingTitle('')), findsOneWidget);
        expect(find.text(AppStrings.homeLinkLastFmButton), findsNothing);
        expect(find.text(AppStrings.homeNoMixesTitle), findsNothing);
        expect(find.text(AppStrings.homeNoServiceTitle), findsNothing);
        pending.complete(const RecommendationProvidersUnavailable());
        await tester.pumpAndSettle();
      });

      testWidgets('ningún servicio trabaja: no promete mixes', (
        WidgetTester tester,
      ) async {
        await _pump(
          tester,
          shell: shell,
          linkState: LastFmLinkState.notConfigured,
          mixes: const <MixSummary>[],
          providers:
              const RecommendationProvidersLoaded(<RecommendationProvider>[
                RecommendationProvider(
                  id: RecommendationProviderId.listenbrainz,
                  state: RecommendationProviderState.unavailable,
                ),
              ]),
        );
        expect(find.text(AppStrings.homeNoServiceTitle), findsOneWidget);
        expect(find.text(AppStrings.homeNoServiceMessage), findsOneWidget);
        expect(find.text(AppStrings.homeNoMixesMessage), findsNothing);
        expect(find.text(AppStrings.homeLinkLastFmButton), findsNothing);
      });

      testWidgets('Last.fm no configurado en el servidor: sin botón', (
        WidgetTester tester,
      ) async {
        await _pump(
          tester,
          shell: shell,
          linkState: LastFmLinkState.notConfigured,
          mixes: const <MixSummary>[],
          providers: _withLastFm,
        );
        expect(find.text(AppStrings.homeLinkLastFmButton), findsNothing);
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
        expect(find.text(AppStrings.homeLinkLastFmPrompt), findsNothing);
      });
    });
  }
}
