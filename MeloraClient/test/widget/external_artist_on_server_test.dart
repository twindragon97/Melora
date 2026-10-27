// M10 v2 C5 (B.5): sección «On your server» en la página externa de artista.
// Sale antes de Top songs cuando el catálogo trae pistas o álbumes del artista;
// se oculta con listas vacías y cuando el bloque falta (página degradada o
// servidor anterior); la tarjeta de álbum abre la ruta del catálogo.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/routing/routes.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/external_page_repository.dart';
import 'package:melora_client/data/api/search_responses.dart';
import 'package:melora_client/features/search/external_artist_screen.dart';
import 'package:melora_client/state/external_page_providers.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_external_page_repository.dart';
import '../support/search_screen_fixtures.dart';

const String _browseId = 'UC_abc';

Map<String, dynamic> _albumRow() => <String, dynamic>{
  'id': 'al-9',
  'title': 'Server Album',
  'release_date': '1990-09-24',
  'release_type': 'album',
  'edition': 'standard',
  'total_tracks': 10,
  'artwork': null,
};

ExternalPageResult<ExternalArtistPage> _page({Object? onYourServer}) {
  return ExternalPageSuccess<ExternalArtistPage>(
    ExternalArtistPage.fromJson(<String, dynamic>{
      'artist': <String, dynamic>{
        'browse_id': _browseId,
        'name': 'Remote Band',
        'monthly_listeners': null,
      },
      'top_tracks': <dynamic>[
        <String, dynamic>{
          'video_id': 'vid-9',
          'title': 'Only On Provider',
          'artists': <dynamic>['Remote Band'],
          'album_title': 'Provider Album',
          'duration_ms': 200000,
          'explicit': false,
        },
      ],
      'albums': <dynamic>[],
      'singles': <dynamic>[],
      'related': <dynamic>[],
      'external': <String, dynamic>{'status': 'ok'},
      'on_your_server': ?onYourServer,
    }),
  );
}

Map<String, dynamic> _withRows() => <String, dynamic>{
  'tracks': <dynamic>[localTrackRowFixture()],
  'albums': <dynamic>[_albumRow()],
  'total_tracks': 1,
};

Future<void> _pump(
  WidgetTester tester,
  MeloraShell shell,
  ExternalPageResult<ExternalArtistPage> result,
) async {
  tester.view.physicalSize = shell == MeloraShell.desktop
      ? const Size(1440, 4000)
      : const Size(412, 4000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final FakeExternalPageRepository repository = FakeExternalPageRepository(
    artistResult: result,
  );
  final GoRouter router = GoRouter(
    routes: <RouteBase>[
      GoRoute(
        path: '/',
        builder: (_, _) =>
            const Scaffold(body: ExternalArtistScreen(browseId: _browseId)),
      ),
      GoRoute(
        path: Routes.albumPagePattern,
        builder: (_, GoRouterState state) =>
            Text('catalog-album:${state.pathParameters['ref']}'),
      ),
    ],
  );
  addTearDown(router.dispose);
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        platformOverrideProvider.overrideWithValue(shell),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        externalArtistPageProvider.overrideWith(
          (ref, String browseId) =>
              repository.artist(baseUrl: 'http://x', browseId: browseId),
        ),
      ],
      child: MaterialApp.router(
        theme: shell == MeloraShell.desktop
            ? MeloraTheme.desktop()
            : MeloraTheme.mobile(),
        routerConfig: router,
      ),
    ),
  );
  await tester.pump();
  await tester.pump();
}

void main() {
  test('on_your_server: tolerante con lo que no se puede leer', () {
    expect(ExternalArtistOnServer.tryParse(null), isNull);
    expect(ExternalArtistOnServer.tryParse('texto'), isNull);

    final ExternalArtistOnServer? parsed = ExternalArtistOnServer.tryParse(
      <String, dynamic>{
        'tracks': <dynamic>[
          localTrackRowFixture(),
          <String, dynamic>{'roto': true},
          'no es un objeto',
        ],
        'albums': <dynamic>[_albumRow(), <String, dynamic>{}],
        'total_tracks': 'tres',
      },
    );
    expect(parsed, isNotNull);
    expect(parsed!.tracks, hasLength(1));
    expect(parsed.albums, hasLength(1));
    expect(parsed.totalTracks, 0);

    // Un bloque con tipos equivocados no rompe la página entera.
    final ExternalArtistOnServer? empty = ExternalArtistOnServer.tryParse(
      <String, dynamic>{'tracks': 5, 'albums': 'x'},
    );
    expect(empty!.isEmpty, isTrue);
  });

  for (final MeloraShell shell in MeloraShell.values) {
    group(shell.name, () {
      testWidgets('con filas y álbumes pinta la sección antes de Top songs', (
        tester,
      ) async {
        await _pump(tester, shell, _page(onYourServer: _withRows()));

        expect(find.text(AppStrings.searchOnYourServer), findsOneWidget);
        expect(find.text('Thunderstruck'), findsOneWidget);
        expect(find.text('Server Album'), findsOneWidget);
        final double sectionTop = tester
            .getTopLeft(find.text(AppStrings.searchOnYourServer))
            .dy;
        final double providerTop = tester
            .getTopLeft(find.text('Only On Provider'))
            .dy;
        expect(sectionTop, lessThan(providerTop));
      });

      testWidgets('con listas vacías la sección no sale', (tester) async {
        await _pump(
          tester,
          shell,
          _page(
            onYourServer: <String, dynamic>{
              'tracks': <dynamic>[],
              'albums': <dynamic>[],
              'total_tracks': 0,
            },
          ),
        );

        expect(find.text('Only On Provider'), findsOneWidget);
        expect(find.text(AppStrings.searchOnYourServer), findsNothing);
      });

      testWidgets('sin el bloque (degradada o anterior) no sale', (
        tester,
      ) async {
        await _pump(tester, shell, _page());

        expect(find.text('Only On Provider'), findsOneWidget);
        expect(find.text(AppStrings.searchOnYourServer), findsNothing);
      });

      testWidgets('la tarjeta de álbum abre el álbum del catálogo', (
        tester,
      ) async {
        await _pump(tester, shell, _page(onYourServer: _withRows()));

        await tester.tap(find.text('Server Album'));
        await tester.pumpAndSettle();

        expect(find.text('catalog-album:al-9'), findsOneWidget);
      });
    });
  }
}
