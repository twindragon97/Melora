// Perfil → Recommendations: la entrada del perfil y la lista de servicios de
// recomendación configurados en el servidor, en móvil y en escritorio.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/routing/routes.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/recommendation_providers_repository.dart';
import 'package:melora_client/domain/lastfm.dart';
import 'package:melora_client/features/lastfm/lastfm_screen.dart';
import 'package:melora_client/features/profile/profile_screen.dart';
import 'package:melora_client/features/recommendations/recommendations_screen.dart';
import 'package:melora_client/features/settings/desktop_settings_screen.dart';
import 'package:melora_client/state/lastfm_controller.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/recommendation_providers_provider.dart';
import 'package:melora_client/ui/strings/app_catalog.dart';
import 'package:melora_client/ui/strings/app_strings.dart';
import 'package:melora_client/ui/strings/spanish.dart';

class _FixedLastFm extends LastFmController {
  _FixedLastFm(this._fixed);

  final LastFmStatus _fixed;

  @override
  LastFmStatus build() => _fixed;
}

LastFmStatus _status(LastFmLinkState linkState, {bool proRequired = false}) =>
    LastFmStatus(
      linkState: linkState,
      readiness: PersonalizationReadiness.insufficient,
      instance: LastFmInstance(
        isConfigured: linkState != LastFmLinkState.notConfigured,
        proRequired: proRequired,
      ),
    );

Future<void> _pump(
  WidgetTester tester,
  MeloraShell shell,
  Widget Function() home,
  LastFmStatus status,
) async {
  final bool isDesktop = shell == MeloraShell.desktop;
  tester.view.physicalSize = isDesktop
      ? const Size(1400, 4000)
      : const Size(412, 4000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final GoRouter router = GoRouter(
    routes: <RouteBase>[
      GoRoute(
        path: '/',
        builder: (_, _) => Scaffold(body: home()),
      ),
      GoRoute(
        path: Routes.settingsLinkedAccountsLastFm,
        builder: (_, _) => const Scaffold(body: LastFmScreen()),
      ),
    ],
  );
  addTearDown(router.dispose);
  await tester.pumpWidget(
    ProviderScope(
      retry: (_, _) => null,
      overrides: [
        platformOverrideProvider.overrideWithValue(shell),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        lastFmControllerProvider.overrideWith(() => _FixedLastFm(status)),
        recommendationProvidersProvider.overrideWith(
          (Ref ref) async => const RecommendationProvidersNotSupported(),
        ),
      ],
      child: MaterialApp.router(
        routerConfig: router,
        theme: isDesktop ? MeloraTheme.desktop() : MeloraTheme.mobile(),
      ),
    ),
  );
  await tester.pump();
}

void main() {
  tearDown(() {
    AppCatalog.activate(AppLocale.english);
    AppCatalog.replaceSpanish(spanishTable);
  });

  final Map<String, (MeloraShell, Widget Function())> entries =
      <String, (MeloraShell, Widget Function())>{
        'Perfil móvil': (MeloraShell.mobile, () => const ProfileScreen()),
        'Ajustes escritorio': (
          MeloraShell.desktop,
          () => const DesktopSettingsScreen(),
        ),
      };

  for (final MapEntry<String, (MeloraShell, Widget Function())> entry
      in entries.entries) {
    group('Entrada en ${entry.key}', () {
      testWidgets('dice Recommendations con su subtítulo y ya no Last.fm', (
        WidgetTester tester,
      ) async {
        await _pump(
          tester,
          entry.value.$1,
          entry.value.$2,
          _status(LastFmLinkState.linked),
        );
        expect(find.text('Recommendations'), findsOneWidget);
        expect(
          find.text('Services that learn from what you play'),
          findsOneWidget,
        );
        expect(find.text('Last.fm'), findsNothing);
      });

      testWidgets('en español dice Recomendaciones con su subtítulo', (
        WidgetTester tester,
      ) async {
        AppCatalog.activate(AppLocale.spanish);
        await _pump(
          tester,
          entry.value.$1,
          entry.value.$2,
          _status(LastFmLinkState.linked),
        );
        expect(find.text('Recomendaciones'), findsOneWidget);
        expect(
          find.text('Servicios que aprenden de lo que escuchas'),
          findsOneWidget,
        );
      });
    });
  }

  for (final MeloraShell shell in MeloraShell.values) {
    group('Pantalla Recommendations en ${shell.name}', () {
      testWidgets('lista Last.fm cuando está configurado', (
        WidgetTester tester,
      ) async {
        await _pump(
          tester,
          shell,
          () => const RecommendationsScreen(),
          _status(LastFmLinkState.notLinked),
        );
        expect(find.text('Last.fm'), findsOneWidget);
        expect(find.text(AppStrings.profileLastFmNotConnected), findsOneWidget);
        expect(find.text(AppStrings.recommendationsEmpty), findsNothing);
      });

      testWidgets('no lista Last.fm si no está configurado y lo explica', (
        WidgetTester tester,
      ) async {
        await _pump(
          tester,
          shell,
          () => const RecommendationsScreen(),
          _status(LastFmLinkState.notConfigured),
        );
        expect(find.text('Last.fm'), findsNothing);
        expect(find.text(AppStrings.recommendationsEmpty), findsOneWidget);
      });

      testWidgets('con Pro requerido la fila dice que está en pausa', (
        WidgetTester tester,
      ) async {
        await _pump(
          tester,
          shell,
          () => const RecommendationsScreen(),
          _status(LastFmLinkState.linked, proRequired: true),
        );
        expect(find.text(AppStrings.recommendationsPausedPro), findsOneWidget);
      });

      testWidgets('pulsar Last.fm abre la pantalla de Last.fm', (
        WidgetTester tester,
      ) async {
        await _pump(
          tester,
          shell,
          () => const RecommendationsScreen(),
          _status(LastFmLinkState.notLinked),
        );
        await tester.tap(find.text('Last.fm'));
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 400));
        expect(find.byType(LastFmScreen), findsOneWidget);
      });
    });
  }
}
