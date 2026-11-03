// M23b C4: la página de mix lee `GET /me/mixes/{id}` y es de sólo lectura. Las
// filas se construyen con la forma JSON del servidor (repositorio real sobre un
// adaptador de red falso), en las dos shells.

import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/bulk_downloads_repository.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/data/api/mixes_repository.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/data/system_browser.dart';
import 'package:melora_client/domain/session.dart';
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
  permissions: const <Permission>{Permission.downloadsRequest},
  avatarArtworkId: null,
  memberSince: DateTime.utc(2026, 1, 1),
  trackCount: 0,
);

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
    permissions: const <Permission>{Permission.downloadsRequest},
    rememberDevice: false,
    activeSessions: const <Session>[],
  );
}

class _JsonAdapter implements HttpClientAdapter {
  _JsonAdapter(this.status, this.body);

  final int status;
  final Object? body;

  @override
  void close({bool force = false}) {}

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async => ResponseBody.fromString(
    jsonEncode(body),
    status,
    headers: <String, List<String>>{
      Headers.contentTypeHeader: <String>[Headers.jsonContentType],
    },
  );
}

class _RecordingBulk implements BulkDownloadsRepository {
  final List<BulkSource> started = <BulkSource>[];

  @override
  Future<BulkDownloadsResult<StartBulkOutcome>> start({
    required String baseUrl,
    required BulkSource source,
    bool acknowledgeDeferral = false,
  }) async {
    started.add(source);
    return BulkDownloadsSuccess<StartBulkOutcome>(
      BulkCreated(
        BulkSummary(
          id: 'bulk-1',
          source: source,
          state: BulkState.inProgress,
          createdAt: null,
          itemCount: 1,
          downloadSummary: null,
          revision: null,
        ),
      ),
    );
  }

  @override
  dynamic noSuchMethod(Invocation invocation) =>
      throw UnimplementedError('${invocation.memberName}');
}

Map<String, dynamic> _row(
  int index, {
  String availability = 'not_available',
  List<String> actions = const <String>['download'],
}) {
  final Map<String, dynamic> row = localTrackRowFixture();
  row['item_id'] = 'item-$index';
  row['position'] = index;
  final Map<String, dynamic> track = row['track'] as Map<String, dynamic>;
  track['id'] = 'track-$index';
  track['title'] = 'Canción $index';
  track['variant_key'] = 'vk-$index';
  track['availability'] = availability == 'available'
      ? 'available'
      : 'metadata_only';
  row['availability'] = availability;
  row['available_actions'] = actions;
  return row;
}

Map<String, dynamic> _mixJson(List<Map<String, dynamic>> items) =>
    <String, dynamic>{
      'id': _mixId,
      'kind': 'daily',
      'slot': 1,
      'generated_at': '2026-11-03T12:00:00Z',
      'item_count': items.length,
      'artist_names': <String>['AC/DC'],
      'artwork': <Map<String, dynamic>>[],
      'version': 1,
      'items': items,
    };

Future<({ProviderContainer container, _RecordingBulk bulk})> _pump(
  WidgetTester tester,
  MeloraShell shell, {
  int status = 200,
  Object? body,
}) async {
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = shell == MeloraShell.desktop
      ? const Size(1440, 4000)
      : const Size(412, 4000);
  addTearDown(tester.view.reset);
  final Dio dio = Dio(
    BaseOptions(validateStatus: (int? s) => s != null && s < 300),
  )..httpClientAdapter = _JsonAdapter(status, body);
  final _RecordingBulk bulk = _RecordingBulk();
  final ProviderContainer container = ProviderContainer(
    overrides: [
      ...quietDownloadRowsReader,
      platformOverrideProvider.overrideWithValue(shell),
      sessionControllerProvider.overrideWith(_Session.new),
      mixesRepositoryProvider.overrideWithValue(DioMixesRepository(dio)),
      bulkDownloadsRepositoryProvider.overrideWithValue(bulk),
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
      systemBrowserLauncherProvider.overrideWithValue((Uri _) async => true),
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
  return (container: container, bulk: bulk);
}

Finder _downloadAll(MeloraShell shell) => shell == MeloraShell.desktop
    ? find.text(AppStrings.albumDownloadAll)
    : find.byTooltip(AppStrings.albumDownloadAll);

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    group('${shell.name}:', () {
      testWidgets('metadatos, atribución y filas en estados mezclados', (
        WidgetTester tester,
      ) async {
        await _pump(
          tester,
          shell,
          body: _mixJson(<Map<String, dynamic>>[
            _row(1, availability: 'available', actions: <String>['play']),
            _row(2),
            _row(3, availability: 'queued', actions: <String>['cancel']),
          ]),
        );

        expect(find.text('Daily Mix 1'), findsWidgets);
        expect(find.textContaining('Made for Joel'), findsOneWidget);
        expect(find.textContaining('3 songs'), findsOneWidget);
        expect(find.textContaining('Updated'), findsOneWidget);
        expect(find.text(AppStrings.lastFmPoweredBy), findsOneWidget);
        expect(find.text('Canción 1'), findsOneWidget);
        expect(find.text('Canción 2'), findsOneWidget);
        expect(find.text('Canción 3'), findsOneWidget);
        expect(find.text(AppStrings.playlistSaveAsPlaylist), findsNothing);
        expect(find.byTooltip(AppStrings.playlistSaveAsPlaylist), findsNothing);
      });

      testWidgets('«Download all» pide el origen mix con el id del mix', (
        WidgetTester tester,
      ) async {
        final harness = await _pump(
          tester,
          shell,
          body: _mixJson(<Map<String, dynamic>>[_row(1), _row(2)]),
        );

        await tester.tap(_downloadAll(shell));
        for (int i = 0; i < 6; i++) {
          await tester.pump(const Duration(milliseconds: 100));
        }

        expect(harness.bulk.started, hasLength(1));
        expect(harness.bulk.started.single.kind, BulkSourceKind.mix);
        expect(harness.bulk.started.single.id, _mixId);
      });

      testWidgets('un mix de 25 pistas sin audio no rompe Play ni las filas', (
        WidgetTester tester,
      ) async {
        final harness = await _pump(
          tester,
          shell,
          body: _mixJson(<Map<String, dynamic>>[
            for (int i = 1; i <= 25; i++) _row(i),
          ]),
        );

        expect(find.textContaining('25 songs'), findsOneWidget);
        await tester.tap(find.text(AppStrings.albumPlay));
        await tester.pump();

        expect(tester.takeException(), isNull);
        expect(
          harness.container.read(playbackControllerProvider).currentTrackId,
          isNull,
        );
        expect(find.text('Canción 1'), findsOneWidget);
      });

      testWidgets('404: «This mix could not be found»', (
        WidgetTester tester,
      ) async {
        await _pump(
          tester,
          shell,
          status: 404,
          body: <String, dynamic>{'code': 'mix.not_found'},
        );

        expect(find.text(AppStrings.mixNotFound), findsOneWidget);
      });

      testWidgets(
        'un fallo del servidor no parece un 404 ni una página vacía',
        (WidgetTester tester) async {
          await _pump(tester, shell, status: 500, body: <String, dynamic>{});

          expect(find.text(AppStrings.mixLoadFailed), findsOneWidget);
          expect(find.text(AppStrings.mixNotFound), findsNothing);
        },
      );

      testWidgets('un mix vacío dice que es un mix, no una playlist', (
        WidgetTester tester,
      ) async {
        await _pump(tester, shell, body: _mixJson(<Map<String, dynamic>>[]));

        expect(find.text(AppStrings.mixEmpty), findsOneWidget);
        expect(find.text(AppStrings.playlistEmpty), findsNothing);
      });

      testWidgets('mientras carga enseña una espera', (
        WidgetTester tester,
      ) async {
        final Completer<void> never = Completer<void>();
        addTearDown(() => never.complete());
        await tester.pumpWidget(
          ProviderScope(
            overrides: [
              platformOverrideProvider.overrideWithValue(shell),
              sessionControllerProvider.overrideWith(_Session.new),
              mixDetailProvider(_mixId).overrideWith((Ref ref) async {
                await never.future;
                throw StateError('no llega');
              }),
            ],
            child: MaterialApp(
              theme: shell == MeloraShell.desktop
                  ? MeloraTheme.desktop()
                  : MeloraTheme.mobile(),
              home: const Scaffold(body: MixScreen(mixId: _mixId)),
            ),
          ),
        );
        await tester.pump();

        expect(find.byType(CircularProgressIndicator), findsOneWidget);
        expect(find.text(AppStrings.mixNotFound), findsNothing);
      });
    });
  }
}
