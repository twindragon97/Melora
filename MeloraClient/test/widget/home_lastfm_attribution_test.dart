// El crédito «Powered by Last.fm» solo sale si los mixes pueden venir de
// Last.fm: servidor anterior, o cuenta con Last.fm vinculado y servicio
// activo o en pausa. Las filas de proveedores pasan por `fromJson` con la
// forma que emite el servidor.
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

RecommendationProvidersResult _lastFmListed(String state) {
  final RecommendationProvidersLoaded? loaded =
      RecommendationProvidersLoaded.fromJson(<String, dynamic>{
        'providers': <Map<String, dynamic>>[
          <String, dynamic>{'id': 'lastfm', 'state': state},
        ],
      });
  return loaded!;
}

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

Future<bool> _shows({
  required LastFmLinkState linkState,
  required Future<RecommendationProvidersResult> Function() providers,
}) async {
  final ProviderContainer container = ProviderContainer(
    overrides: [
      lastFmControllerProvider.overrideWith(() => _FixedLastFm(linkState)),
      recommendationProvidersProvider.overrideWith((Ref ref) => providers()),
    ],
  );
  addTearDown(container.dispose);
  final ProviderSubscription<bool> subscription = container.listen(
    showsLastFmMixAttributionProvider,
    (_, _) {},
  );
  try {
    await container.read(recommendationProvidersProvider.future);
  } on Object {
    // Una lista fallida es parte del caso: el crédito no se afirma.
  }
  final bool value = subscription.read();
  subscription.close();
  return value;
}

Future<void> _pumpHome(
  WidgetTester tester, {
  required MeloraShell shell,
  required LastFmLinkState linkState,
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
        mixesProvider.overrideWith((Ref ref) async => _dailyMix()),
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
  group('showsLastFmMixAttributionProvider', () {
    test('vinculado y en pausa: sí', () async {
      expect(
        await _shows(
          linkState: LastFmLinkState.linked,
          providers: () async => _lastFmListed('paused'),
        ),
        isTrue,
      );
    });

    test('vinculado y activo: sí', () async {
      expect(
        await _shows(
          linkState: LastFmLinkState.linked,
          providers: () async => _lastFmListed('active'),
        ),
        isTrue,
      );
    });

    test('sin vincular y en pausa: no', () async {
      expect(
        await _shows(
          linkState: LastFmLinkState.notLinked,
          providers: () async => _lastFmListed('paused'),
        ),
        isFalse,
      );
    });

    test('sin vincular y activo: no', () async {
      expect(
        await _shows(
          linkState: LastFmLinkState.notLinked,
          providers: () async => _lastFmListed('active'),
        ),
        isFalse,
      );
    });

    test('servidor anterior: sí, aunque no haya vínculo', () async {
      expect(
        await _shows(
          linkState: LastFmLinkState.notLinked,
          providers: () async => const RecommendationProvidersNotSupported(),
        ),
        isTrue,
      );
    });

    test('vinculado con la lista sin cargar: no', () async {
      final ProviderContainer container = ProviderContainer(
        overrides: [
          lastFmControllerProvider.overrideWith(
            () => _FixedLastFm(LastFmLinkState.linked),
          ),
          recommendationProvidersProvider.overrideWith(
            (Ref ref) => Future<RecommendationProvidersResult>.delayed(
              const Duration(days: 1),
            ),
          ),
        ],
      );
      addTearDown(container.dispose);
      expect(container.read(showsLastFmMixAttributionProvider), isFalse);
    });
  });

  for (final MeloraShell shell in MeloraShell.values) {
    group('Inicio ${shell.name}', () {
      testWidgets('sin Last.fm vinculado no sale el crédito de Last.fm', (
        WidgetTester tester,
      ) async {
        await _pumpHome(
          tester,
          shell: shell,
          linkState: LastFmLinkState.notLinked,
          providers: _lastFmListed('paused'),
        );
        expect(find.text('Daily Mix 1'), findsOneWidget);
        expect(find.text(AppStrings.lastFmPoweredBy), findsNothing);
      });

      testWidgets('con Last.fm vinculado sale el crédito una vez', (
        WidgetTester tester,
      ) async {
        await _pumpHome(
          tester,
          shell: shell,
          linkState: LastFmLinkState.linked,
          providers: _lastFmListed('paused'),
        );
        expect(find.text(AppStrings.lastFmPoweredBy), findsOneWidget);
      });
    });
  }
}
