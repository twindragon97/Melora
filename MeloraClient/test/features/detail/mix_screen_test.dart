// La página de mix lee `GET /me/mixes/{id}` y es de sólo lectura. Las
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
import 'package:melora_client/data/api/recommendation_providers_repository.dart';
import 'package:melora_client/data/api/downloads_responses.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/features/downloads/list_header_refresh.dart'
    show kListHeaderRefreshDelay;
import 'package:melora_client/state/download_sync_store.dart';
import 'package:melora_client/data/system_browser.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/track.dart' show Availability;
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/features/detail/playlist_screen.dart';
import 'package:melora_client/state/external_download_controller.dart'
    show downloadTickSchedulerProvider;
import 'package:melora_client/state/mixes_providers.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/recommendation_providers_provider.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../../support/fake_library_saves_repository.dart';
import '../../support/fake_playlist_view_sort_store.dart';
import '../../support/fake_record_store.dart';
import '../../support/quiet_downloads_sync.dart';
import '../../support/search_screen_fixtures.dart';

const DownloadListRow _queuedRow = DownloadListRow(
  jobId: 'job-1',
  trackId: 'track-1',
  variantKey: 'vk-1',
  state: 'queued',
  rowState: DownloadRowState.queued,
  phase: null,
  bytesDone: null,
  bytesTotal: null,
  percent: null,
  speedBps: null,
  etaS: null,
  failureReason: null,
  failureClass: null,
  resolutionId: null,
  externalVideoId: null,
  displaySnapshot: null,
);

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

  int status;
  Object? body;
  int calls = 0;

  @override
  void close({bool force = false}) {}

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    calls++;
    return ResponseBody.fromString(
      jsonEncode(body),
      status,
      headers: <String, List<String>>{
        Headers.contentTypeHeader: <String>[Headers.jsonContentType],
      },
    );
  }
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

Map<String, dynamic> _mixJson(
  List<Map<String, dynamic>> items, {
  String kind = 'daily',
  bool isFilling = false,
  String? title,
}) => <String, dynamic>{
      'id': _mixId,
      'kind': kind,
      'slot': 1,
      'title': ?title,
      'is_filling': isFilling,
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
  _JsonAdapter? adapter,
}) async {
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = shell == MeloraShell.desktop
      ? const Size(1440, 4000)
      : const Size(412, 4000);
  addTearDown(tester.view.reset);
  final Dio dio = Dio(
    BaseOptions(validateStatus: (int? s) => s != null && s < 300),
  )..httpClientAdapter = adapter ?? _JsonAdapter(status, body);
  final _RecordingBulk bulk = _RecordingBulk();
  final ProviderContainer container = ProviderContainer(
    overrides: [
      ...quietDownloadRowsReader,
      platformOverrideProvider.overrideWithValue(shell),
      sessionControllerProvider.overrideWith(_Session.new),
      mixesRepositoryProvider.overrideWithValue(DioMixesRepository(dio)),
      // Un servidor anterior: sólo conoce Last.fm y lo atribuye siempre.
      recommendationProvidersProvider.overrideWith(
        (Ref ref) async => const RecommendationProvidersNotSupported(),
      ),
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

      testWidgets('radio llenándose y vacía: «Building your radio…»', (
        WidgetTester tester,
      ) async {
        await _pump(
          tester,
          shell,
          body: _mixJson(
            <Map<String, dynamic>>[],
            kind: 'radio',
            isFilling: true,
            title: 'AC/DC Radio',
          ),
        );

        expect(find.text('AC/DC Radio'), findsWidgets);
        expect(find.text(AppStrings.radioBuilding), findsOneWidget);
        expect(find.text(AppStrings.mixEmpty), findsNothing);
        expect(find.text(AppStrings.radioNotEnoughMusic), findsNothing);
      });

      testWidgets('radio con menos de 5 pistas sigue en «Building…» y las '
          'enseña', (WidgetTester tester) async {
        await _pump(
          tester,
          shell,
          body: _mixJson(<Map<String, dynamic>>[
            _row(1),
            _row(2),
          ], kind: 'radio', isFilling: true),
        );

        expect(find.text(AppStrings.radioBuilding), findsOneWidget);
        expect(find.text('Canción 1'), findsOneWidget);
        expect(find.text('Canción 2'), findsOneWidget);
      });

      testWidgets('radio con 5 pistas ya no dice «Building…»', (
        WidgetTester tester,
      ) async {
        await _pump(
          tester,
          shell,
          body: _mixJson(<Map<String, dynamic>>[
            for (int i = 1; i <= 5; i++) _row(i),
          ], kind: 'radio', isFilling: true),
        );

        expect(find.text(AppStrings.radioBuilding), findsNothing);
        expect(find.text('Canción 5'), findsOneWidget);
      });

      testWidgets('radio sin pistas y sin llenarse: «Not enough music…»', (
        WidgetTester tester,
      ) async {
        await _pump(
          tester,
          shell,
          body: _mixJson(<Map<String, dynamic>>[], kind: 'radio'),
        );

        expect(find.text(AppStrings.radioNotEnoughMusic), findsOneWidget);
        expect(find.text(AppStrings.radioBuilding), findsNothing);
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

      testWidgets('un 404 al releer sustituye al mix que ya estaba pintado', (
        WidgetTester tester,
      ) async {
        final _JsonAdapter adapter = _JsonAdapter(
          200,
          _mixJson(<Map<String, dynamic>>[_row(1), _row(2)]),
        );
        final harness = await _pump(tester, shell, adapter: adapter);
        expect(find.text('Canción 1'), findsOneWidget);

        adapter.status = 404;
        adapter.body = <String, dynamic>{'code': 'mix.not_found'};
        harness.container.invalidate(mixDetailProvider(_mixId));
        for (int i = 0; i < 10; i++) {
          await tester.pump(const Duration(milliseconds: 100));
        }

        expect(find.text(AppStrings.mixNotFound), findsOneWidget);
        expect(find.text('Canción 1'), findsNothing);
        expect(find.text('Canción 2'), findsNothing);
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

      testWidgets('una fila que termina de descargarse se queda reproducible, '
          'sin rueda ni parpadeo', (WidgetTester tester) async {
        final _JsonAdapter adapter = _JsonAdapter(
          200,
          _mixJson(<Map<String, dynamic>>[_row(1)]),
        );
        final harness = await _pump(tester, shell, adapter: adapter);
        final String notOnServerLabel = AppStrings.availabilityLabel(
          Availability.notAvailable,
          shell,
        );
        final String queuedLabel = AppStrings.availabilityLabel(
          Availability.queued,
          shell,
        );
        expect(adapter.calls, 1);
        expect(find.text(notOnServerLabel), findsWidgets);
        final DownloadSyncStore store = harness.container.read(
          downloadSyncStoreProvider.notifier,
        );

        store.applyChanged(
          version: 1,
          upserts: const <DownloadListRow>[_queuedRow],
          removed: const <RemovedDownloadRow>[],
          bulks: const <Map<String, Object?>>[],
          summary: null,
        );
        await tester.pump();
        expect(find.text(queuedLabel), findsWidgets);

        // El worker publica la pista: el servidor ya la da por disponible.
        adapter.body = _mixJson(<Map<String, dynamic>>[
          _row(1, availability: 'available', actions: <String>['play']),
        ]);
        store.applyChanged(
          version: 2,
          upserts: const <DownloadListRow>[],
          removed: const <RemovedDownloadRow>[
            RemovedDownloadRow(
              trackId: 'track-1',
              variantKey: 'vk-1',
              externalVideoId: null,
              rowState: 'available',
            ),
          ],
          bulks: const <Map<String, Object?>>[],
          summary: null,
        );
        await tester.pump(kListHeaderRefreshDelay);
        // Mientras el detalle se relee no hay rueda y la fila sigue ahí.
        await tester.pump();
        expect(find.byType(CircularProgressIndicator), findsNothing);
        expect(find.text('Canción 1'), findsOneWidget);
        await tester.pump(const Duration(milliseconds: 100));
        await tester.pump(const Duration(milliseconds: 100));

        expect(adapter.calls, 2);
        expect(find.byType(CircularProgressIndicator), findsNothing);
        expect(find.text('Canción 1'), findsOneWidget);
        expect(find.text(notOnServerLabel), findsNothing);
        expect(find.text(queuedLabel), findsNothing);
      });

      testWidgets('mientras carga enseña una espera', (
        WidgetTester tester,
      ) async {
        final Completer<void> never = Completer<void>();
        addTearDown(() => never.complete());
        await tester.pumpWidget(
          ProviderScope(
            overrides: [
              ...quietDownloadRowsReader,
              downloadTickSchedulerProvider.overrideWithValue((_, _) => () {}),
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
        await tester.pump(const Duration(milliseconds: 100));

        expect(find.byType(CircularProgressIndicator), findsOneWidget);
        expect(find.text(AppStrings.mixNotFound), findsNothing);
      });
    });
  }
}
