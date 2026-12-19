// Perfil → Recommendations con la lista del servidor: Last.fm y ListenBrainz
// según `/me/recommendation-providers`, y la pantalla informativa de
// ListenBrainz con su atribución, en móvil y en escritorio.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/routing/routes.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/recommendation_providers_repository.dart';
import 'package:melora_client/data/system_browser.dart';
import 'package:melora_client/domain/lastfm.dart';
import 'package:melora_client/features/lastfm/lastfm_screen.dart';
import 'package:melora_client/features/recommendations/listenbrainz_screen.dart';
import 'package:melora_client/features/recommendations/recommendations_screen.dart';
import 'package:melora_client/state/lastfm_controller.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/ui/strings/app_catalog.dart';
import 'package:melora_client/ui/strings/app_strings.dart';
import 'package:melora_client/ui/strings/spanish.dart';

import '../support/fake_signed_in_session.dart';

class _FixedLastFm extends LastFmController {
  _FixedLastFm(this._fixed);

  final LastFmStatus _fixed;

  @override
  LastFmStatus build() => _fixed;
}

class _FakeRepository implements RecommendationProvidersRepository {
  _FakeRepository(this.result, {this.pending});

  final RecommendationProvidersResult result;
  Completer<RecommendationProvidersResult>? pending;
  int calls = 0;

  @override
  Future<RecommendationProvidersResult> fetchProviders({
    required String baseUrl,
  }) async {
    calls++;
    return pending?.future ?? result;
  }
}

RecommendationProvidersResult _list(
  Map<RecommendationProviderId, RecommendationProviderState> entries,
) => RecommendationProvidersLoaded(<RecommendationProvider>[
  for (final MapEntry<RecommendationProviderId, RecommendationProviderState>
      entry
      in entries.entries)
    RecommendationProvider(id: entry.key, state: entry.value),
]);

LastFmStatus _lastFmStatus(LastFmLinkState linkState) => LastFmStatus(
  linkState: linkState,
  readiness: PersonalizationReadiness.insufficient,
  instance: LastFmInstance(
    isConfigured: linkState != LastFmLinkState.notConfigured,
    proRequired: false,
  ),
);

Future<List<Uri>> _pump(
  WidgetTester tester,
  MeloraShell shell,
  Widget Function() home, {
  required RecommendationProvidersResult result,
  LastFmLinkState lastFm = LastFmLinkState.notLinked,
  Completer<RecommendationProvidersResult>? pending,
  _FakeRepository? repository,
}) async {
  final bool isDesktop = shell == MeloraShell.desktop;
  tester.view.physicalSize = isDesktop
      ? const Size(1400, 4000)
      : const Size(412, 4000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final List<Uri> opened = <Uri>[];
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
      GoRoute(
        path: Routes.settingsRecommendationsListenBrainz,
        builder: (_, _) => const Scaffold(body: ListenBrainzScreen()),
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
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        recommendationProvidersRepositoryProvider.overrideWithValue(
          repository ?? _FakeRepository(result, pending: pending),
        ),
        lastFmControllerProvider.overrideWith(
          () => _FixedLastFm(_lastFmStatus(lastFm)),
        ),
        systemBrowserLauncherProvider.overrideWithValue((Uri url) async {
          opened.add(url);
          return true;
        }),
      ],
      child: MaterialApp.router(
        routerConfig: router,
        theme: isDesktop ? MeloraTheme.desktop() : MeloraTheme.mobile(),
      ),
    ),
  );
  await tester.pump();
  await tester.pump();
  return opened;
}

Future<void> _settle(WidgetTester tester) async {
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 400));
}

void main() {
  setUp(() {
    FakeSignedInSession.userId = 'user-a';
  });

  tearDown(() {
    AppCatalog.activate(AppLocale.english);
    AppCatalog.replaceSpanish(spanishTable);
  });

  for (final MeloraShell shell in MeloraShell.values) {
    group('Recommendations con la lista del servidor en ${shell.name}', () {
      testWidgets('ListenBrainz activo se lista con su estado', (
        WidgetTester tester,
      ) async {
        await _pump(
          tester,
          shell,
          () => const RecommendationsScreen(),
          result: _list(<RecommendationProviderId, RecommendationProviderState>{
            RecommendationProviderId.lastfm: RecommendationProviderState.active,
            RecommendationProviderId.listenbrainz:
                RecommendationProviderState.active,
          }),
        );
        expect(find.text('Last.fm'), findsOneWidget);
        expect(find.text('ListenBrainz'), findsOneWidget);
        expect(
          find.text(AppStrings.recommendationsStateActive),
          findsOneWidget,
        );
        expect(find.text(AppStrings.recommendationsEmpty), findsNothing);
      });

      testWidgets('ListenBrainz en pausa se lista como en pausa', (
        WidgetTester tester,
      ) async {
        await _pump(
          tester,
          shell,
          () => const RecommendationsScreen(),
          result: _list(<RecommendationProviderId, RecommendationProviderState>{
            RecommendationProviderId.listenbrainz:
                RecommendationProviderState.paused,
          }),
        );
        expect(find.text('ListenBrainz'), findsOneWidget);
        expect(
          find.text(AppStrings.recommendationsStatePaused),
          findsOneWidget,
        );
      });

      testWidgets('ListenBrainz unavailable no se lista', (
        WidgetTester tester,
      ) async {
        await _pump(
          tester,
          shell,
          () => const RecommendationsScreen(),
          result: _list(<RecommendationProviderId, RecommendationProviderState>{
            RecommendationProviderId.lastfm: RecommendationProviderState.active,
            RecommendationProviderId.listenbrainz:
                RecommendationProviderState.unavailable,
          }),
        );
        expect(find.text('ListenBrainz'), findsNothing);
        expect(find.text('Last.fm'), findsOneWidget);
      });

      for (final LastFmLinkState linkState in <LastFmLinkState>[
        LastFmLinkState.linked,
        LastFmLinkState.pending,
        LastFmLinkState.authError,
      ]) {
        testWidgets(
          'sin Last.fm en la lista se lista si hay vínculo (${linkState.name})',
          (WidgetTester tester) async {
            await _pump(
              tester,
              shell,
              () => const RecommendationsScreen(),
              result:
                  _list(<RecommendationProviderId, RecommendationProviderState>{
                    RecommendationProviderId.listenbrainz:
                        RecommendationProviderState.active,
                  }),
              lastFm: linkState,
            );
            expect(find.text('Last.fm'), findsOneWidget);
            expect(find.text('ListenBrainz'), findsOneWidget);
          },
        );
      }

      testWidgets('sin Last.fm en la lista ni vínculo no se lista', (
        WidgetTester tester,
      ) async {
        await _pump(
          tester,
          shell,
          () => const RecommendationsScreen(),
          result: _list(<RecommendationProviderId, RecommendationProviderState>{
            RecommendationProviderId.listenbrainz:
                RecommendationProviderState.active,
          }),
        );
        expect(find.text('Last.fm'), findsNothing);
        expect(find.text('ListenBrainz'), findsOneWidget);
      });

      testWidgets('mientras la lista carga no dice que no hay servicios', (
        WidgetTester tester,
      ) async {
        final Completer<RecommendationProvidersResult> pending =
            Completer<RecommendationProvidersResult>();
        await _pump(
          tester,
          shell,
          () => const RecommendationsScreen(),
          result: const RecommendationProvidersUnavailable(),
          lastFm: LastFmLinkState.notConfigured,
          pending: pending,
        );
        expect(find.text(AppStrings.recommendationsEmpty), findsNothing);
        expect(find.text(AppStrings.homeLoadError), findsNothing);
        pending.complete(
          _list(<RecommendationProviderId, RecommendationProviderState>{
            RecommendationProviderId.listenbrainz:
                RecommendationProviderState.active,
          }),
        );
        await tester.pump();
        await tester.pump();
        expect(find.text('ListenBrainz'), findsOneWidget);
      });

      testWidgets('un fallo (503) es un error con reintento, no un vacío', (
        WidgetTester tester,
      ) async {
        final _FakeRepository repository = _FakeRepository(
          const RecommendationProvidersUnavailable(),
        );
        await _pump(
          tester,
          shell,
          () => const RecommendationsScreen(),
          result: const RecommendationProvidersUnavailable(),
          repository: repository,
        );
        expect(find.text(AppStrings.homeLoadError), findsOneWidget);
        expect(find.text('Last.fm'), findsNothing);
        expect(find.text(AppStrings.recommendationsEmpty), findsNothing);
        final int before = repository.calls;
        await tester.tap(find.text(AppStrings.retry));
        await tester.pump();
        await tester.pump();
        expect(repository.calls, greaterThan(before));
      });

      for (final LastFmLinkState linkState in <LastFmLinkState>[
        LastFmLinkState.notLinked,
        LastFmLinkState.notConfigured,
      ]) {
        testWidgets(
          'durante el reintento (${linkState.name}) no sale Last.fm y hay '
          'señal de espera',
          (WidgetTester tester) async {
            final _FakeRepository repository = _FakeRepository(
              const RecommendationProvidersUnavailable(),
            );
            await _pump(
              tester,
              shell,
              () => const RecommendationsScreen(),
              result: const RecommendationProvidersUnavailable(),
              lastFm: linkState,
              repository: repository,
            );
            expect(find.text(AppStrings.homeLoadError), findsOneWidget);
            repository.pending = Completer<RecommendationProvidersResult>();

            await tester.tap(find.text(AppStrings.retry));
            await tester.pump();
            await tester.pump();

            expect(find.text('Last.fm'), findsNothing);
            expect(find.text(AppStrings.recommendationsEmpty), findsNothing);
            expect(find.byType(CircularProgressIndicator), findsOneWidget);
            expect(find.text(AppStrings.homeLoadError), findsOneWidget);
            expect(find.text(AppStrings.retry), findsNothing);

            repository.pending!.complete(
              _list(<RecommendationProviderId, RecommendationProviderState>{
                RecommendationProviderId.listenbrainz:
                    RecommendationProviderState.active,
              }),
            );
            await tester.pump();
            await tester.pump();
            expect(find.byType(CircularProgressIndicator), findsNothing);
            expect(find.text('ListenBrainz'), findsOneWidget);
          },
        );
      }

      testWidgets('un fallo (503) con Last.fm vinculado conserva su fila', (
        WidgetTester tester,
      ) async {
        await _pump(
          tester,
          shell,
          () => const RecommendationsScreen(),
          result: const RecommendationProvidersUnavailable(),
          lastFm: LastFmLinkState.linked,
        );
        expect(find.text('Last.fm'), findsOneWidget);
        expect(find.text(AppStrings.homeLoadError), findsOneWidget);
        expect(find.text(AppStrings.retry), findsOneWidget);
      });

      testWidgets('ningún servicio utilizable dice que no hay servicios', (
        WidgetTester tester,
      ) async {
        await _pump(
          tester,
          shell,
          () => const RecommendationsScreen(),
          result: _list(<RecommendationProviderId, RecommendationProviderState>{
            RecommendationProviderId.listenbrainz:
                RecommendationProviderState.unavailable,
          }),
        );
        expect(find.text(AppStrings.recommendationsEmpty), findsOneWidget);
      });

      testWidgets('servidor anterior (404): se comporta como antes', (
        WidgetTester tester,
      ) async {
        await _pump(
          tester,
          shell,
          () => const RecommendationsScreen(),
          result: const RecommendationProvidersNotSupported(),
        );
        expect(find.text('Last.fm'), findsOneWidget);
        expect(find.text('ListenBrainz'), findsNothing);
      });

      testWidgets('servidor anterior sin Last.fm configurado: lo explica', (
        WidgetTester tester,
      ) async {
        await _pump(
          tester,
          shell,
          () => const RecommendationsScreen(),
          result: const RecommendationProvidersNotSupported(),
          lastFm: LastFmLinkState.notConfigured,
        );
        expect(find.text('Last.fm'), findsNothing);
        expect(find.text(AppStrings.recommendationsEmpty), findsOneWidget);
      });

      testWidgets('pulsar Last.fm sigue abriendo su pantalla', (
        WidgetTester tester,
      ) async {
        await _pump(
          tester,
          shell,
          () => const RecommendationsScreen(),
          result: _list(<RecommendationProviderId, RecommendationProviderState>{
            RecommendationProviderId.lastfm: RecommendationProviderState.active,
          }),
        );
        await tester.tap(find.text('Last.fm'));
        await _settle(tester);
        expect(find.byType(LastFmScreen), findsOneWidget);
      });

      testWidgets('pulsar ListenBrainz abre su pantalla informativa', (
        WidgetTester tester,
      ) async {
        await _pump(
          tester,
          shell,
          () => const RecommendationsScreen(),
          result: _list(<RecommendationProviderId, RecommendationProviderState>{
            RecommendationProviderId.listenbrainz:
                RecommendationProviderState.active,
          }),
        );
        await tester.tap(find.text('ListenBrainz'));
        await _settle(tester);
        expect(find.byType(ListenBrainzScreen), findsOneWidget);
      });
    });

    group('Pantalla ListenBrainz en ${shell.name}', () {
      testWidgets('dice que no hay cuenta, el estado y la atribución', (
        WidgetTester tester,
      ) async {
        await _pump(
          tester,
          shell,
          () => const ListenBrainzScreen(),
          result: _list(<RecommendationProviderId, RecommendationProviderState>{
            RecommendationProviderId.listenbrainz:
                RecommendationProviderState.active,
          }),
        );
        expect(find.text(AppStrings.listenBrainzIntro), findsOneWidget);
        expect(find.text(AppStrings.recommendationsStatus), findsOneWidget);
        expect(
          find.text(AppStrings.recommendationsStateActive),
          findsOneWidget,
        );
        expect(
          find.text(
            'Data from ListenBrainz and MusicBrainz (MetaBrainz Foundation); tags CC BY-NC-SA 3.0',
          ),
          findsOneWidget,
        );
      });

      testWidgets('la atribución sale en español', (WidgetTester tester) async {
        AppCatalog.activate(AppLocale.spanish);
        await _pump(
          tester,
          shell,
          () => const ListenBrainzScreen(),
          result: _list(<RecommendationProviderId, RecommendationProviderState>{
            RecommendationProviderId.listenbrainz:
                RecommendationProviderState.active,
          }),
        );
        expect(
          find.text(
            'Datos de ListenBrainz y MusicBrainz (MetaBrainz Foundation); etiquetas CC BY-NC-SA 3.0',
          ),
          findsOneWidget,
        );
      });

      testWidgets('los tres enlaces abren su dirección en el navegador', (
        WidgetTester tester,
      ) async {
        final List<Uri> opened = await _pump(
          tester,
          shell,
          () => const ListenBrainzScreen(),
          result: _list(<RecommendationProviderId, RecommendationProviderState>{
            RecommendationProviderId.listenbrainz:
                RecommendationProviderState.active,
          }),
        );
        for (final String host in <String>[
          'listenbrainz.org',
          'musicbrainz.org',
          'creativecommons.org',
        ]) {
          await tester.tap(find.text(host));
          await tester.pump();
        }
        expect(opened.map((Uri url) => url.toString()), <String>[
          'https://listenbrainz.org',
          'https://musicbrainz.org',
          'https://creativecommons.org/licenses/by-nc-sa/3.0/',
        ]);
      });
    });
  }
}
