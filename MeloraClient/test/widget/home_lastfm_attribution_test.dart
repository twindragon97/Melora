// El crédito «Powered by Last.fm» sale a todas las cuentas con Last.fm activo
// (el grafo es de la instancia), y en pausa sólo a las que tienen o tuvieron
// vínculo; un servidor anterior también lo lleva. Las filas de proveedores pasan por `fromJson` con la
// forma que emite el servidor.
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

RecommendationProvidersResult _lastFmListed(String state) {
  final RecommendationProvidersLoaded? loaded =
      RecommendationProvidersLoaded.fromJson(<String, dynamic>{
        'providers': <Map<String, dynamic>>[
          <String, dynamic>{'id': 'lastfm', 'state': state},
        ],
      });
  return loaded!;
}

RecommendationProvidersResult _onlyListenBrainzListed() {
  final RecommendationProvidersLoaded? loaded =
      RecommendationProvidersLoaded.fromJson(<String, dynamic>{
        'providers': <Map<String, dynamic>>[
          <String, dynamic>{'id': 'listenbrainz', 'state': 'active'},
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

    test('con vínculo caído (authError) y en pausa: sí', () async {
      expect(
        await _shows(
          linkState: LastFmLinkState.authError,
          providers: () async => _lastFmListed('paused'),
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

    test('sin vincular y activo: sí, el grafo es de la instancia', () async {
      expect(
        await _shows(
          linkState: LastFmLinkState.notLinked,
          providers: () async => _lastFmListed('active'),
        ),
        isTrue,
      );
    });

    test('con vínculo pendiente y en pausa: sí', () async {
      expect(
        await _shows(
          linkState: LastFmLinkState.pending,
          providers: () async => _lastFmListed('paused'),
        ),
        isTrue,
      );
    });

    test('con el vínculo sin determinar y en pausa: no', () async {
      expect(
        await _shows(
          linkState: LastFmLinkState.unknown,
          providers: () async => _lastFmListed('paused'),
        ),
        isFalse,
      );
    });

    test('Last.fm no disponible y vinculado: sí, los mixes siguen en pie', () async {
      expect(
        await _shows(
          linkState: LastFmLinkState.linked,
          providers: () async => _lastFmListed('unavailable'),
        ),
        isTrue,
      );
    });

    test('Last.fm no disponible y sin vincular: no', () async {
      expect(
        await _shows(
          linkState: LastFmLinkState.notLinked,
          providers: () async => _lastFmListed('unavailable'),
        ),
        isFalse,
      );
    });

    test('Last.fm ausente de la lista y vinculado: sí', () async {
      expect(
        await _shows(
          linkState: LastFmLinkState.linked,
          providers: () async => _onlyListenBrainzListed(),
        ),
        isTrue,
      );
    });

    test('Last.fm ausente de la lista y nunca configurado: no', () async {
      expect(
        await _shows(
          linkState: LastFmLinkState.notConfigured,
          providers: () async => _onlyListenBrainzListed(),
        ),
        isFalse,
      );
    });

    test('lista fallida y con el vínculo caído: sí', () async {
      expect(
        await _shows(
          linkState: LastFmLinkState.authError,
          providers: () async => throw StateError('falló'),
        ),
        isTrue,
      );
    });

    test('lista fallida y con el vínculo sin determinar: no', () async {
      expect(
        await _shows(
          linkState: LastFmLinkState.unknown,
          providers: () async => throw StateError('falló'),
        ),
        isFalse,
      );
    });

    test('recargando la lista no se afirma nada, ni con el valor previo', () async {
      final List<Completer<RecommendationProvidersResult>> requests =
          <Completer<RecommendationProvidersResult>>[];
      final ProviderContainer container = ProviderContainer(
        overrides: [
          lastFmControllerProvider.overrideWith(
            () => _FixedLastFm(LastFmLinkState.linked),
          ),
          recommendationProvidersProvider.overrideWith((Ref ref) {
            final Completer<RecommendationProvidersResult> request =
                Completer<RecommendationProvidersResult>();
            requests.add(request);
            return request.future;
          }),
        ],
      );
      addTearDown(container.dispose);
      final ProviderSubscription<bool> subscription = container.listen(
        showsLastFmMixAttributionProvider,
        (_, _) {},
      );
      addTearDown(subscription.close);
      requests.single.complete(_lastFmListed('paused'));
      await container.read(recommendationProvidersProvider.future);
      expect(subscription.read(), isTrue);

      container.invalidate(recommendationProvidersProvider);
      expect(subscription.read(), isFalse);

      requests.last.complete(_lastFmListed('paused'));
      await container.read(recommendationProvidersProvider.future);
      expect(subscription.read(), isTrue);

      // Como al cambiar de cuenta o de servidor: carga con el valor previo
      // guardado, sin exponerlo como dato.
      container.invalidate(recommendationProvidersProvider, asReload: true);
      expect(subscription.read(), isFalse);

      requests.last.complete(_lastFmListed('paused'));
      await container.read(recommendationProvidersProvider.future);
      expect(subscription.read(), isTrue);
    });

    test('lista fallida y vinculado: sí, por prudencia', () async {
      expect(
        await _shows(
          linkState: LastFmLinkState.linked,
          providers: () async => throw StateError('falló'),
        ),
        isTrue,
      );
    });

    test('lista no utilizable y vinculado: sí, por prudencia', () async {
      expect(
        await _shows(
          linkState: LastFmLinkState.linked,
          providers: () async => const RecommendationProvidersUnavailable(),
        ),
        isTrue,
      );
    });

    test('lista fallida y sin vincular: no', () async {
      expect(
        await _shows(
          linkState: LastFmLinkState.notLinked,
          providers: () async => throw StateError('falló'),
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
            (Ref ref) => Completer<RecommendationProvidersResult>().future,
          ),
        ],
      );
      addTearDown(container.dispose);
      expect(container.read(showsLastFmMixAttributionProvider), isFalse);
    });
  });

  for (final MeloraShell shell in MeloraShell.values) {
    group('Inicio ${shell.name}', () {
      testWidgets('sin vincular y Last.fm en pausa no sale el crédito', (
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

      testWidgets('sin vincular y Last.fm activo sale el crédito', (
        WidgetTester tester,
      ) async {
        await _pumpHome(
          tester,
          shell: shell,
          linkState: LastFmLinkState.notLinked,
          providers: _lastFmListed('active'),
        );
        expect(find.text(AppStrings.lastFmPoweredBy), findsOneWidget);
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
