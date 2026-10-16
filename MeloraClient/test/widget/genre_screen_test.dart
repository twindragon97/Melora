// Página de género (M7 C7): cabecera y las dos clases de fila, cada estado,
// el género validado antes de pedir, y las casillas de Browse que la abren
// (móvil y escritorio).

import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart' hide SearchController;
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/routing/routes.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/api_client.dart';
import 'package:melora_client/data/api/external_page_repository.dart';
import 'package:melora_client/data/api/search_responses.dart';
import 'package:melora_client/features/search/desktop_search_screen.dart';
import 'package:melora_client/features/search/genre_screen.dart';
import 'package:melora_client/features/search/search_screen.dart';
import 'package:melora_client/state/external_page_providers.dart';
import 'package:melora_client/domain/playback_context.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/search_controller.dart';
import 'package:melora_client/ui/error_state.dart';
import 'package:melora_client/ui/loading_state.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_external_page_repository.dart';
import '../support/search_screen_fixtures.dart';

ExternalPageResult<ExternalGenrePage> _page({
  String status = 'ok',
  List<Map<String, dynamic>>? tracks,
}) {
  final bool isOk = status == 'ok';
  return ExternalPageSuccess<ExternalGenrePage>(
    ExternalGenrePage.fromJson(<String, dynamic>{
      'genre': 'rock',
      'tracks': isOk
          ? (tracks ??
                <Map<String, dynamic>>[
                  localTrackRowFixture(),
                  <String, dynamic>{
                    'video_id': 'vid-9',
                    'title': 'Only On Provider',
                    'artists': <dynamic>['AC/DC'],
                    'album_title': null,
                    'duration_ms': null,
                    'explicit': false,
                  },
                ])
          : <dynamic>[],
      'external': <String, dynamic>{'status': status},
    }),
  );
}

void _sizeFor(WidgetTester tester, MeloraShell shell) {
  tester.view.physicalSize = shell == MeloraShell.desktop
      ? const Size(1440, 4000)
      : const Size(412, 4000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
}

ThemeData _themeFor(MeloraShell shell) =>
    shell == MeloraShell.desktop ? MeloraTheme.desktop() : MeloraTheme.mobile();

Future<void> _pump(
  WidgetTester tester,
  FakeExternalPageRepository repository,
  MeloraShell shell, {
  String genre = 'rock',
  Completer<void>? gate,
}) async {
  _sizeFor(tester, shell);
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        platformOverrideProvider.overrideWithValue(shell),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        externalGenrePageProvider.overrideWith((ref, String genre) async {
          await gate?.future;
          return repository.genre(baseUrl: 'http://x', genre: genre);
        }),
      ],
      child: MaterialApp(
        theme: _themeFor(shell),
        home: Scaffold(body: GenreScreen(genre: genre)),
      ),
    ),
  );
  await tester.pump();
  await tester.pump();
}

class _FakeAdapter implements HttpClientAdapter {
  final List<RequestOptions> requests = <RequestOptions>[];

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    requests.add(options);
    return ResponseBody.fromString(
      jsonEncode(<String, dynamic>{
        'genre': 'classical',
        'tracks': <dynamic>[],
        'external': <String, dynamic>{'status': 'ok'},
      }),
      200,
      headers: <String, List<String>>{
        Headers.contentTypeHeader: <String>['application/json'],
      },
    );
  }

  @override
  void close({bool force = false}) {}
}

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    group('${shell.name}:', () {
      testWidgets('cabecera con el nombre de la casilla y las dos filas', (
        tester,
      ) async {
        final FakeExternalPageRepository repository =
            FakeExternalPageRepository(genreResult: _page());
        await _pump(tester, repository, shell);

        expect(repository.genreCalls, <String>['rock']);
        expect(find.text('Rock'), findsWidgets);
        expect(find.text('Thunderstruck'), findsOneWidget);
        expect(find.text('Only On Provider'), findsOneWidget);
        expect(find.text(AppStrings.albumPlay), findsNothing);
        expect(find.text(AppStrings.albumShuffle), findsNothing);
      });

      testWidgets('classical se titula Classics', (tester) async {
        await _pump(
          tester,
          FakeExternalPageRepository(genreResult: _page()),
          shell,
          genre: 'classical',
        );

        expect(find.text('Classics'), findsWidgets);
      });

      testWidgets('género desconocido: no se pide y no hay reintento', (
        tester,
      ) async {
        final FakeExternalPageRepository repository =
            FakeExternalPageRepository(genreResult: _page());
        await _pump(tester, repository, shell, genre: 'jazz');

        expect(repository.genreCalls, isEmpty);
        expect(find.text(AppStrings.genreNotFound), findsOneWidget);
        expect(find.text(AppStrings.retry), findsNothing);
      });

      testWidgets('sin pistas: mensaje de género vacío', (tester) async {
        await _pump(
          tester,
          FakeExternalPageRepository(
            genreResult: _page(tracks: <Map<String, dynamic>>[]),
          ),
          shell,
        );

        expect(find.text(AppStrings.genreEmpty), findsOneWidget);
      });

      testWidgets('cargando', (tester) async {
        final Completer<void> gate = Completer<void>();
        addTearDown(() {
          if (!gate.isCompleted) gate.complete();
        });
        await _pump(
          tester,
          FakeExternalPageRepository(genreResult: _page()),
          shell,
          gate: gate,
        );

        expect(find.byType(LoadingState), findsOneWidget);
      });

      testWidgets('unavailable del proveedor, con reintento', (tester) async {
        final FakeExternalPageRepository repository =
            FakeExternalPageRepository(
              genreResult: _page(status: 'unavailable'),
            );
        await _pump(tester, repository, shell);

        expect(find.text(AppStrings.genreUnavailable), findsOneWidget);
        expect(find.byType(ErrorState), findsOneWidget);

        await tester.tap(find.text(AppStrings.retry));
        await tester.pump();
        await tester.pump();
        expect(repository.genreCalls, <String>['rock', 'rock']);
      });

      testWidgets('rate_limited del proveedor', (tester) async {
        await _pump(
          tester,
          FakeExternalPageRepository(
            genreResult: _page(status: 'rate_limited'),
          ),
          shell,
        );

        expect(find.text(AppStrings.genreRateLimited), findsOneWidget);
      });

      testWidgets('error de red: reintentar vuelve a pedirlo', (tester) async {
        final FakeExternalPageRepository repository =
            FakeExternalPageRepository(
              genreResult: const ExternalPageFailure<ExternalGenrePage>(
                ExternalPageError.network,
              ),
            );
        await _pump(tester, repository, shell);
        expect(find.text(AppStrings.catalogServerUnavailable), findsOneWidget);

        await tester.tap(find.text(AppStrings.retry));
        await tester.pump();
        await tester.pump();

        expect(repository.genreCalls, <String>['rock', 'rock']);
      });
    });
  }

  group('repositorio', () {
    DioExternalPageRepository repositoryWith(_FakeAdapter adapter) {
      final Dio dio = createMeloraDio(platformName: 'windows');
      dio.httpClientAdapter = adapter;
      return DioExternalPageRepository(dio);
    }

    test('pide /api/v1/genres/{genre} con un género válido', () async {
      final _FakeAdapter adapter = _FakeAdapter();
      final ExternalPageResult<ExternalGenrePage> result = await repositoryWith(
        adapter,
      ).genre(baseUrl: 'https://music.melora.io/', genre: 'classical');

      expect(result, isA<ExternalPageSuccess<ExternalGenrePage>>());
      expect(
        adapter.requests.single.uri.toString(),
        'https://music.melora.io/api/v1/genres/classical',
      );
    });

    test('un género fuera de los tres falla sin red', () async {
      final _FakeAdapter adapter = _FakeAdapter();
      final DioExternalPageRepository repository = repositoryWith(adapter);
      for (final String bad in <String>[
        '',
        'jazz',
        'Rock',
        'rock/..',
        'rock?',
      ]) {
        final ExternalPageResult<ExternalGenrePage> result = await repository
            .genre(baseUrl: 'https://music.melora.io', genre: bad);
        expect(
          (result as ExternalPageFailure<ExternalGenrePage>).error,
          ExternalPageError.invalidBrowseId,
          reason: bad,
        );
      }
      expect(adapter.requests, isEmpty);
    });
  });

  group('búsqueda: las casillas abren la página del género', () {
    Future<GoRouter> pumpIdleSearch(
      WidgetTester tester,
      MeloraShell shell,
    ) async {
      _sizeFor(tester, shell);
      final bool isDesktop = shell == MeloraShell.desktop;
      final GoRouter router = GoRouter(
        routes: <RouteBase>[
          GoRoute(
            path: '/',
            builder: (_, _) => isDesktop
                ? const Scaffold(body: DesktopSearchScreen())
                : const SearchScreen(),
          ),
          GoRoute(
            path: Routes.genrePattern,
            builder: (_, GoRouterState state) =>
                Text('abierto ${state.pathParameters['genre']}'),
          ),
        ],
      );
      addTearDown(router.dispose);
      await tester.pumpWidget(
        ProviderScope(
          overrides: [
            platformOverrideProvider.overrideWithValue(shell),
            searchControllerProvider.overrideWith(
              () => StubSearchController(const SearchState.initial()),
            ),
          ],
          child: MaterialApp.router(
            theme: _themeFor(shell),
            routerConfig: router,
          ),
        ),
      );
      await tester.pump();
      return router;
    }

    for (final MeloraShell shell in MeloraShell.values) {
      testWidgets('${shell.name}: tocar Rock abre /genre/rock', (tester) async {
        await pumpIdleSearch(tester, shell);

        await tester.tap(find.text('Rock'));
        await tester.pumpAndSettle();

        expect(find.text('abierto rock'), findsOneWidget);
      });

      testWidgets('${shell.name}: Classics abre classical', (tester) async {
        await pumpIdleSearch(tester, shell);

        await tester.tap(find.text('Classics'));
        await tester.pumpAndSettle();

        expect(find.text('abierto classical'), findsOneWidget);
      });
    }
  });

  for (final MeloraShell shell in MeloraShell.values) {
    testWidgets('${shell.name}: tocar una pista local reproduce con el '
        'contexto del género (su slug)', (tester) async {
      await _pump(
        tester,
        FakeExternalPageRepository(genreResult: _page()),
        shell,
      );

      await tester.tap(find.text('Thunderstruck'));
      await tester.pump();

      final ProviderContainer container = ProviderScope.containerOf(
        tester.element(find.byType(GenreScreen)),
      );
      expect(
        container.read(playbackControllerProvider).playbackContext,
        const PlaybackContext.genre('rock'),
      );
    });
  }
}
