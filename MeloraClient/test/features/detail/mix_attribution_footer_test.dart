// El pie de atribución de ListenBrainz en el detalle de un mix: sólo en los
// mixes de género y sólo con ListenBrainz activo, en las dos shells. Las
// respuestas del servidor pasan por el repositorio real sobre un adaptador de
// red falso.

import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/data/api/mixes_repository.dart';
import 'package:melora_client/data/api/recommendation_providers_repository.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/data/system_browser.dart';
import 'package:melora_client/domain/lastfm.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/state/lastfm_controller.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/features/detail/playlist_screen.dart';
import 'package:melora_client/state/external_download_controller.dart'
    show downloadTickSchedulerProvider;
import 'package:melora_client/state/mixes_providers.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../../support/fake_library_saves_repository.dart';
import '../../support/fake_playlist_view_sort_store.dart';
import '../../support/fake_record_store.dart';
import '../../support/quiet_downloads_sync.dart';
import '../../support/search_screen_fixtures.dart';

const String _mixId = '9b1d2f64-3c0e-4f0a-9a57-8d3e5c1a6b22';

final User _user = User(
  id: 'u1',
  username: 'u1',
  displayName: 'Joel',
  email: 'u1@melora.test',
  role: Role.listener,
  permissions: const <Permission>{},
  avatarArtworkId: null,
  memberSince: DateTime.utc(2026, 1, 1),
  trackCount: 0,
);

class _FixedLastFm extends LastFmController {
  _FixedLastFm(this.linkState);

  final LastFmLinkState linkState;

  @override
  LastFmStatus build() => LastFmStatus(
    linkState: linkState,
    readiness: PersonalizationReadiness.insufficient,
  );
}

class _Session extends SessionController {
  @override
  SessionState build() => SessionState(
    phase: ConnectionPhase.authenticated,
    server: const ServerInfo(
      serverName: 'Melora',
      url: 'http://melora.test',
      productId: 'melora',
      apiVersion: 'v1',
      minimumClientVersion: '1.0.0',
      authenticationRequired: true,
      serverVersion: '1.4.0',
      serverFeatures: <String>[],
    ),
    user: _user,
    permissions: const <Permission>{},
    rememberDevice: false,
    activeSessions: const <Session>[],
  );
}

/// Contesta el mix y la lista de proveedores; `providersStatus` 404 imita a un
/// servidor anterior.
class _ServerAdapter implements HttpClientAdapter {
  _ServerAdapter({required this.mix, required this.providersStatus});

  final Map<String, dynamic> mix;
  final int providersStatus;

  @override
  void close({bool force = false}) {}

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    final bool isProviders = options.path.endsWith('/recommendation-providers');
    return ResponseBody.fromString(
      jsonEncode(
        isProviders ? <String, dynamic>{'providers': _providers} : mix,
      ),
      isProviders ? providersStatus : 200,
      headers: <String, List<String>>{
        Headers.contentTypeHeader: <String>[Headers.jsonContentType],
      },
    );
  }
}

List<Map<String, dynamic>> _providers = <Map<String, dynamic>>[];

Map<String, dynamic> _providerJson(String id, String state) =>
    <String, dynamic>{'id': id, 'state': state, 'capabilities': <String>[]};

Map<String, dynamic> _mixJson(String kind) {
  final Map<String, dynamic> row = localTrackRowFixture();
  row['item_id'] = 'item-1';
  row['position'] = 1;
  final Map<String, dynamic> track = row['track'] as Map<String, dynamic>;
  track['id'] = 'track-1';
  track['title'] = 'Canción 1';
  return <String, dynamic>{
    'id': _mixId,
    'kind': kind,
    'slot': 1,
    'title': 'Rock Mix',
    'is_filling': false,
    'generated_at': '2026-11-03T12:00:00Z',
    'item_count': 1,
    'artist_names': <String>['AC/DC'],
    'artwork': <Map<String, dynamic>>[],
    'version': 1,
    'items': <Map<String, dynamic>>[row],
  };
}

Future<List<Uri>> _pump(
  WidgetTester tester,
  MeloraShell shell, {
  required String kind,
  required List<Map<String, dynamic>> providers,
  int providersStatus = 200,
  LastFmLinkState lastFmLink = LastFmLinkState.linked,
}) async {
  _providers = providers;
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = shell == MeloraShell.desktop
      ? const Size(1440, 4000)
      : const Size(412, 4000);
  addTearDown(tester.view.reset);
  final Dio dio =
      Dio(BaseOptions(validateStatus: (int? s) => s != null && s < 300))
        ..httpClientAdapter = _ServerAdapter(
          mix: _mixJson(kind),
          providersStatus: providersStatus,
        );
  final List<Uri> opened = <Uri>[];
  final ProviderContainer container = ProviderContainer(
    overrides: [
      ...quietDownloadRowsReader,
      platformOverrideProvider.overrideWithValue(shell),
      sessionControllerProvider.overrideWith(_Session.new),
      lastFmControllerProvider.overrideWith(() => _FixedLastFm(lastFmLink)),
      mixesRepositoryProvider.overrideWithValue(DioMixesRepository(dio)),
      recommendationProvidersRepositoryProvider.overrideWithValue(
        DioRecommendationProvidersRepository(dio),
      ),
      playbackSchedulerProvider.overrideWithValue((_, _) {}),
      toastSchedulerProvider.overrideWithValue((_, _) {}),
      librarySavesRepositoryProvider.overrideWithValue(
        FakeLibrarySavesRepository(),
      ),
      listenOutboxStoreProvider.overrideWithValue(FakeRecordStore()),
      playlistViewSortStoreProvider.overrideWithValue(
        FakePlaylistViewSortStore(),
      ),
      downloadTickSchedulerProvider.overrideWithValue((_, _) => () {}),
      systemBrowserLauncherProvider.overrideWithValue((Uri uri) async {
        opened.add(uri);
        return true;
      }),
    ],
  );
  addTearDown(container.dispose);
  await tester.pumpWidget(
    UncontrolledProviderScope(
      container: container,
      child: MaterialApp(
        theme: shell == MeloraShell.desktop
            ? MeloraTheme.desktop()
            : MeloraTheme.mobile(),
        home: const Scaffold(body: MixScreen(mixId: _mixId)),
      ),
    ),
  );
  for (int i = 0; i < 10; i++) {
    await tester.pump(const Duration(milliseconds: 100));
  }
  return opened;
}

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    group('${shell.name}:', () {
      final Finder footer = find.text(AppStrings.listenBrainzAttribution);

      testWidgets('género con ListenBrainz activo: pie que abre ListenBrainz', (
        WidgetTester tester,
      ) async {
        final List<Uri> opened = await _pump(
          tester,
          shell,
          kind: 'genre',
          providers: <Map<String, dynamic>>[
            _providerJson('listenbrainz', 'active'),
          ],
        );

        expect(find.text('Canción 1'), findsOneWidget);
        expect(footer, findsOneWidget);

        await tester.ensureVisible(footer);
        await tester.tap(footer);
        await tester.pump();
        expect(opened, <Uri>[Uri.parse('https://listenbrainz.org')]);
      });

      testWidgets('género con ListenBrainz en pausa: conserva el pie', (
        WidgetTester tester,
      ) async {
        await _pump(
          tester,
          shell,
          kind: 'genre',
          providers: <Map<String, dynamic>>[
            _providerJson('listenbrainz', 'paused'),
            _providerJson('lastfm', 'active'),
          ],
        );

        expect(find.text('Canción 1'), findsOneWidget);
        expect(footer, findsOneWidget);
      });

      testWidgets('género con ListenBrainz no disponible: sin pie', (
        WidgetTester tester,
      ) async {
        await _pump(
          tester,
          shell,
          kind: 'genre',
          providers: <Map<String, dynamic>>[
            _providerJson('listenbrainz', 'unavailable'),
          ],
        );

        expect(find.text('Canción 1'), findsOneWidget);
        expect(footer, findsNothing);
      });

      testWidgets('mix que no es de género con ListenBrainz activo: sin pie', (
        WidgetTester tester,
      ) async {
        await _pump(
          tester,
          shell,
          kind: 'daily',
          providers: <Map<String, dynamic>>[
            _providerJson('listenbrainz', 'active'),
          ],
        );

        expect(find.text('Canción 1'), findsOneWidget);
        expect(footer, findsNothing);
      });

      testWidgets('servidor anterior (404 en los proveedores): sin pie', (
        WidgetTester tester,
      ) async {
        await _pump(
          tester,
          shell,
          kind: 'genre',
          providers: <Map<String, dynamic>>[],
          providersStatus: 404,
        );

        expect(find.text('Canción 1'), findsOneWidget);
        expect(footer, findsNothing);
      });

      group('Powered by Last.fm', () {
        final Finder poweredBy = find.text(AppStrings.lastFmPoweredBy);

        testWidgets('con Last.fm activo se pinta', (WidgetTester tester) async {
          await _pump(
            tester,
            shell,
            kind: 'daily',
            providers: <Map<String, dynamic>>[
              _providerJson('lastfm', 'active'),
            ],
          );
          expect(poweredBy, findsOneWidget);
        });

        testWidgets('con Last.fm activo y sin vincular se pinta', (
          WidgetTester tester,
        ) async {
          await _pump(
            tester,
            shell,
            kind: 'daily',
            providers: <Map<String, dynamic>>[
              _providerJson('lastfm', 'active'),
            ],
            lastFmLink: LastFmLinkState.notLinked,
          );
          expect(find.text('Canción 1'), findsOneWidget);
          expect(poweredBy, findsOneWidget);
        });

        testWidgets('con Last.fm en pausa y sin vincular no se pinta', (
          WidgetTester tester,
        ) async {
          await _pump(
            tester,
            shell,
            kind: 'daily',
            providers: <Map<String, dynamic>>[
              _providerJson('lastfm', 'paused'),
            ],
            lastFmLink: LastFmLinkState.notLinked,
          );
          expect(find.text('Canción 1'), findsOneWidget);
          expect(poweredBy, findsNothing);
        });

        testWidgets('sólo con ListenBrainz y sin Last.fm configurado no se pinta', (
          WidgetTester tester,
        ) async {
          await _pump(
            tester,
            shell,
            kind: 'genre',
            providers: <Map<String, dynamic>>[
              _providerJson('listenbrainz', 'active'),
            ],
            lastFmLink: LastFmLinkState.notConfigured,
          );
          expect(find.text('Canción 1'), findsOneWidget);
          expect(poweredBy, findsNothing);
          expect(footer, findsOneWidget);
        });

        testWidgets('servidor anterior (404): se pinta, como antes', (
          WidgetTester tester,
        ) async {
          await _pump(
            tester,
            shell,
            kind: 'daily',
            providers: <Map<String, dynamic>>[],
            providersStatus: 404,
          );
          expect(poweredBy, findsOneWidget);
        });

        testWidgets('fallo de la lista (503) y sin vincular: no se afirma', (
          WidgetTester tester,
        ) async {
          await _pump(
            tester,
            shell,
            kind: 'daily',
            providers: <Map<String, dynamic>>[],
            providersStatus: 503,
            lastFmLink: LastFmLinkState.notLinked,
          );
          expect(find.text('Canción 1'), findsOneWidget);
          expect(poweredBy, findsNothing);
        });

        testWidgets('fallo de la lista (503) y vinculado: se pinta', (
          WidgetTester tester,
        ) async {
          await _pump(
            tester,
            shell,
            kind: 'daily',
            providers: <Map<String, dynamic>>[],
            providersStatus: 503,
          );
          expect(find.text('Canción 1'), findsOneWidget);
          expect(poweredBy, findsOneWidget);
        });
      });
    });
  }
}
