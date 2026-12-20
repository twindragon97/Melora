// Tarjeta de Inicio sin mixes cuando Last.fm está en pausa por falta de Pro:
// sin vincular no se ofrece «Connect Last.fm» (no daría mixes) y, vinculado,
// si otro servicio trabaja no se dice «en pausa». Las filas de proveedores
// pasan por `fromJson` con la forma que emite el servidor.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart' show ProviderListenable;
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
  _FixedLastFm(this.linkState, {required this.proRequired});

  final LastFmLinkState linkState;
  final bool proRequired;

  @override
  LastFmStatus build() => LastFmStatus(
    linkState: linkState,
    readiness: PersonalizationReadiness.insufficient,
    instance: LastFmInstance(isConfigured: true, proRequired: proRequired),
  );
}

RecommendationProvidersResult _listed(Map<String, String> states) {
  final RecommendationProvidersLoaded? loaded =
      RecommendationProvidersLoaded.fromJson(<String, dynamic>{
        'providers': <Map<String, dynamic>>[
          for (final MapEntry<String, String> e in states.entries)
            <String, dynamic>{'id': e.key, 'state': e.value},
        ],
      });
  return loaded!;
}

ProviderContainer _container({
  required LastFmLinkState linkState,
  required bool proRequired,
  required Future<RecommendationProvidersResult> Function() providers,
}) {
  final ProviderContainer container = ProviderContainer(
    overrides: [
      lastFmControllerProvider.overrideWith(
        () => _FixedLastFm(linkState, proRequired: proRequired),
      ),
      recommendationProvidersProvider.overrideWith((Ref ref) => providers()),
    ],
  );
  addTearDown(container.dispose);
  return container;
}

Future<T> _read<T>(
  ProviderContainer container,
  ProviderListenable<T> provider,
) async {
  final ProviderSubscription<T> subscription = container.listen(
    provider,
    (_, _) {},
  );
  try {
    await container.read(recommendationProvidersProvider.future);
  } on Object {
    // Una lista fallida es parte del caso.
  }
  final T value = subscription.read();
  subscription.close();
  return value;
}

Future<void> _pumpHome(
  WidgetTester tester, {
  required MeloraShell shell,
  required LastFmLinkState linkState,
  required bool proRequired,
  RecommendationProvidersResult? providers,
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
        lastFmControllerProvider.overrideWith(
          () => _FixedLastFm(linkState, proRequired: proRequired),
        ),
        mixesProvider.overrideWith((Ref ref) async => const <MixSummary>[]),
        // Sin lista: un futuro que nunca completa deja la carga pendiente.
        recommendationProvidersProvider.overrideWith(
          (Ref ref) => providers == null
              ? Completer<RecommendationProvidersResult>().future
              : Future<RecommendationProvidersResult>.value(providers),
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
  if (providers == null) {
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));
  } else {
    await tester.pumpAndSettle();
  }
}

void main() {
  group('homeNoMixesPlanProvider.showsConnect', () {
    Future<bool> showsConnect(Map<String, String> states) async {
      final ProviderContainer container = _container(
        linkState: LastFmLinkState.notLinked,
        proRequired: false,
        providers: () async => _listed(states),
      );
      return (await _read(container, homeNoMixesPlanProvider)).showsConnect;
    }

    test(
      'Last.fm en pausa y ListenBrainz activo: no ofrece vincular',
      () async {
        expect(
          await showsConnect(<String, String>{
            'lastfm': 'paused',
            'listenbrainz': 'active',
          }),
          isFalse,
        );
      },
    );

    test('Last.fm activo: ofrece vincular', () async {
      expect(await showsConnect(<String, String>{'lastfm': 'active'}), isTrue);
    });
  });

  group('homeNoMixesPlanProvider.kind', () {
    Future<HomeNoMixesKind> kindFor(Map<String, String> states) async {
      final ProviderContainer container = _container(
        linkState: LastFmLinkState.notLinked,
        proRequired: false,
        providers: () async => _listed(states),
      );
      return (await _read(container, homeNoMixesPlanProvider)).kind;
    }

    test('Last.fm en pausa y ListenBrainz no disponible: nadie genera', () async {
      expect(
        await kindFor(<String, String>{
          'lastfm': 'paused',
          'listenbrainz': 'unavailable',
        }),
        HomeNoMixesKind.noServiceWorking,
      );
    });

    test('Last.fm en pausa y ListenBrainz activo: escuchar música', () async {
      expect(
        await kindFor(<String, String>{
          'lastfm': 'paused',
          'listenbrainz': 'active',
        }),
        HomeNoMixesKind.listenToMusic,
      );
    });
  });

  group('homeLinkedNoMixesNoticeProvider', () {
    Future<HomeLinkedNoMixesNotice> notice({
      required bool proRequired,
      required Future<RecommendationProvidersResult> Function() providers,
    }) async {
      final ProviderContainer container = _container(
        linkState: LastFmLinkState.linked,
        proRequired: proRequired,
        providers: providers,
      );
      return _read(container, homeLinkedNoMixesNoticeProvider);
    }

    test('Pro requerido y ListenBrainz activo: se calienta', () async {
      expect(
        await notice(
          proRequired: true,
          providers: () async => _listed(<String, String>{
            'lastfm': 'paused',
            'listenbrainz': 'active',
          }),
        ),
        HomeLinkedNoMixesNotice.warming,
      );
    });

    test('Pro requerido y sólo Last.fm: tarjeta Pro', () async {
      expect(
        await notice(
          proRequired: true,
          providers: () async => _listed(<String, String>{'lastfm': 'paused'}),
        ),
        HomeLinkedNoMixesNotice.proRequired,
      );
    });

    test('Pro requerido y otro servicio en pausa: tarjeta Pro', () async {
      expect(
        await notice(
          proRequired: true,
          providers: () async => _listed(<String, String>{
            'lastfm': 'paused',
            'listenbrainz': 'paused',
          }),
        ),
        HomeLinkedNoMixesNotice.proRequired,
      );
    });

    test('Pro requerido con la lista cargando: ninguna tarjeta', () async {
      final Completer<RecommendationProvidersResult> never =
          Completer<RecommendationProvidersResult>();
      final ProviderContainer container = _container(
        linkState: LastFmLinkState.linked,
        proRequired: true,
        providers: () => never.future,
      );
      expect(
        container.read(homeLinkedNoMixesNoticeProvider),
        HomeLinkedNoMixesNotice.none,
      );
    });

    test('Pro requerido con la lista fallida: tarjeta Pro', () async {
      expect(
        await notice(
          proRequired: true,
          providers: () => Future<RecommendationProvidersResult>.error(
            StateError('sin lista'),
          ),
        ),
        HomeLinkedNoMixesNotice.proRequired,
      );
    });

    test('recargando la lista con valor previo: ninguna tarjeta', () async {
      final List<Completer<RecommendationProvidersResult>> requests =
          <Completer<RecommendationProvidersResult>>[];
      final ProviderContainer container = _container(
        linkState: LastFmLinkState.linked,
        proRequired: true,
        providers: () {
          final Completer<RecommendationProvidersResult> request =
              Completer<RecommendationProvidersResult>();
          requests.add(request);
          return request.future;
        },
      );
      final ProviderSubscription<HomeLinkedNoMixesNotice> subscription =
          container.listen(homeLinkedNoMixesNoticeProvider, (_, _) {});
      addTearDown(subscription.close);
      final RecommendationProvidersResult listed = _listed(<String, String>{
        'lastfm': 'paused',
        'listenbrainz': 'active',
      });
      requests.single.complete(listed);
      await container.read(recommendationProvidersProvider.future);
      expect(subscription.read(), HomeLinkedNoMixesNotice.warming);

      container.invalidate(recommendationProvidersProvider);
      expect(subscription.read(), HomeLinkedNoMixesNotice.none);

      requests.last.complete(listed);
      await container.read(recommendationProvidersProvider.future);
      expect(subscription.read(), HomeLinkedNoMixesNotice.warming);

      // Como al cambiar de cuenta o de servidor: carga con el valor previo
      // guardado, sin exponerlo como dato.
      container.invalidate(recommendationProvidersProvider, asReload: true);
      expect(subscription.read(), HomeLinkedNoMixesNotice.none);

      requests.last.complete(listed);
      await container.read(recommendationProvidersProvider.future);
      expect(subscription.read(), HomeLinkedNoMixesNotice.warming);
    });

    test('sin Pro requerido: se calienta', () async {
      expect(
        await notice(
          proRequired: false,
          providers: () async => _listed(<String, String>{'lastfm': 'active'}),
        ),
        HomeLinkedNoMixesNotice.warming,
      );
    });
  });

  for (final MeloraShell shell in MeloraShell.values) {
    group('Inicio ${shell.name} con Last.fm en pausa', () {
      testWidgets('sin vincular no sale el botón de vincular', (
        WidgetTester tester,
      ) async {
        await _pumpHome(
          tester,
          shell: shell,
          linkState: LastFmLinkState.notLinked,
          proRequired: true,
          providers: _listed(<String, String>{
            'lastfm': 'paused',
            'listenbrainz': 'active',
          }),
        );
        expect(find.text(AppStrings.homeLinkLastFmButton), findsNothing);
      });

      testWidgets('sin vincular y Last.fm activo sí sale el botón', (
        WidgetTester tester,
      ) async {
        await _pumpHome(
          tester,
          shell: shell,
          linkState: LastFmLinkState.notLinked,
          proRequired: false,
          providers: _listed(<String, String>{'lastfm': 'active'}),
        );
        expect(find.text(AppStrings.homeLinkLastFmButton), findsOneWidget);
      });

      testWidgets('vinculado con ListenBrainz activo dice «calentando»', (
        WidgetTester tester,
      ) async {
        await _pumpHome(
          tester,
          shell: shell,
          linkState: LastFmLinkState.linked,
          proRequired: true,
          providers: _listed(<String, String>{
            'lastfm': 'paused',
            'listenbrainz': 'active',
          }),
        );
        expect(find.text(AppStrings.homeWarmingTitle), findsOneWidget);
        expect(find.text(AppStrings.homeProRequiredTitle), findsNothing);
      });

      testWidgets('vinculado con la lista pendiente no pinta ninguna tarjeta', (
        WidgetTester tester,
      ) async {
        await _pumpHome(
          tester,
          shell: shell,
          linkState: LastFmLinkState.linked,
          proRequired: true,
        );
        // Ancla positiva: Inicio terminó de pintar y la ausencia es real.
        expect(find.text(AppStrings.homeGreetingTitle('')), findsOneWidget);
        expect(find.text(AppStrings.homeProRequiredTitle), findsNothing);
        expect(find.text(AppStrings.homeWarmingTitle), findsNothing);
      });

      testWidgets('vinculado y sólo Last.fm sigue diciendo «en pausa»', (
        WidgetTester tester,
      ) async {
        await _pumpHome(
          tester,
          shell: shell,
          linkState: LastFmLinkState.linked,
          proRequired: true,
          providers: _listed(<String, String>{'lastfm': 'paused'}),
        );
        expect(find.text(AppStrings.homeProRequiredTitle), findsOneWidget);
        expect(find.text(AppStrings.homeWarmingTitle), findsNothing);
      });
    });
  }
}
