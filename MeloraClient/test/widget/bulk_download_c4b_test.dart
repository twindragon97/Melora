// M14 C4b: «Download all» <-> «Cancel download» contra el servidor real en
// Liked Songs y en el álbum externo, en las dos shells.
//
// El doble del repositorio de lotes apunta cada llamada con su fuente y su id:
// una prueba que acepte cualquier argumento no demostraría que el botón pide la
// lista correcta.

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/bulk_downloads_repository.dart';
import 'package:melora_client/data/api/downloads_repository.dart';
import 'package:melora_client/data/api/downloads_responses.dart';
import 'package:melora_client/data/api/external_page_repository.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/data/api/search_responses.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/track.dart' show Availability;
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/features/library/liked_songs_view.dart';
import 'package:melora_client/features/search/external_album_screen.dart';
import 'package:melora_client/state/download_sync_store.dart';
import 'package:melora_client/state/external_album_bulk.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/server_catalog_controller.dart';
import 'package:melora_client/state/server_downloads_controller.dart'
    show serverDownloadsPollSchedulerProvider;
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/primary_button.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_external_page_repository.dart';
import '../support/fake_library_saves_repository.dart';
import '../support/fake_liked_view_sort_store.dart';
import '../support/playlist_download_fakes.dart';
import '../support/playlist_rows.dart';
import '../support/quiet_downloads_sync.dart';

const String _browseId = 'MPREb_abc';

final User _testUser = User(
  id: 'u1',
  username: 'u1',
  displayName: 'U1',
  email: 'u1@melora.test',
  role: Role.listener,
  permissions: const <Permission>{},
  avatarArtworkId: null,
  memberSince: DateTime.utc(2026, 1, 1),
  trackCount: 0,
);

class _Session extends SessionController {
  _Session(this.permissions);

  User? _user = _testUser;

  /// Cambia de usuario (o cierra sesión con `null`) a mitad de una petición.
  void changeUser(User? user) {
    _user = user;
    state = build();
  }

  final Set<Permission> permissions;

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
    permissions: permissions,
    rememberDevice: false,
    activeSessions: const <Session>[],
  );
}

/// Apunta cada llamada; [activeBulk] es la verdad del "servidor" y [onChange]
/// la publica a la lista fingida que la lee al recargar.
class _FakeBulkRepository implements BulkDownloadsRepository {
  _FakeBulkRepository(this.onChange);

  final void Function(ActiveBulk?) onChange;
  final List<BulkSource> started = <BulkSource>[];
  final List<String> cancelled = <String>[];
  final List<String> gets = <String>[];
  final List<BulkSource> previewed = <BulkSource>[];
  final List<bool> acknowledgements = <bool>[];

  /// Si no es `null`, `preview` y `start` esperan a que se complete.
  Completer<void>? gate;

  /// Respuestas de `start` que se sirven antes de la normal, en orden.
  final List<BulkDownloadsResult<StartBulkOutcome>> startScript =
      <BulkDownloadsResult<StartBulkOutcome>>[];
  BulkDownloadsResult<BulkPreview> previewResult = _preview();
  BulkState? stateAfterGet;

  /// `version` de la raíz de las respuestas de crear y cancelar (M19 C4i2).
  int? responseVersion;

  void _set(ActiveBulk? bulk) => onChange(bulk);

  @override
  Future<BulkDownloadsResult<StartBulkOutcome>> start({
    required String baseUrl,
    required BulkSource source,
    bool acknowledgeDeferral = false,
  }) async {
    await gate?.future;
    started.add(source);
    acknowledgements.add(acknowledgeDeferral);
    if (startScript.isNotEmpty) {
      return startScript.removeAt(0);
    }
    _set(const ActiveBulk(id: 'bulk-1', state: BulkState.inProgress));
    return BulkDownloadsSuccess<StartBulkOutcome>(
      BulkCreated(
        _summary('bulk-1', source, BulkState.inProgress, responseVersion),
      ),
    );
  }

  @override
  Future<BulkDownloadsResult<BulkSummary>> cancel({
    required String baseUrl,
    required String bulkId,
  }) async {
    cancelled.add(bulkId);
    _set(null);
    return BulkDownloadsSuccess<BulkSummary>(
      _summary(
        bulkId,
        const BulkSource(kind: BulkSourceKind.unknown, id: ''),
        BulkState.cancelled,
        responseVersion,
      ),
    );
  }

  @override
  Future<BulkDownloadsResult<BulkSummary>> get({
    required String baseUrl,
    required String bulkId,
  }) async {
    gets.add(bulkId);
    return BulkDownloadsSuccess<BulkSummary>(
      _summary(
        bulkId,
        const BulkSource(kind: BulkSourceKind.unknown, id: ''),
        stateAfterGet ?? BulkState.inProgress,
      ),
    );
  }

  @override
  Future<BulkDownloadsResult<BulkPreview>> preview({
    required String baseUrl,
    required BulkSource source,
    bool acknowledgeDeferral = false,
  }) async {
    previewed.add(source);
    await gate?.future;
    return previewResult;
  }

  @override
  Future<BulkDownloadsResult<List<BulkSummary>>> list({
    required String baseUrl,
  }) => throw UnimplementedError();
}

BulkDownloadsResult<BulkPreview> _preview({
  bool wouldJoin = false,
  int? fitsToday,
  int? later,
}) => BulkDownloadsSuccess<BulkPreview>(
  BulkPreview(
    wouldJoin: wouldJoin,
    total: 12,
    missing: 12,
    externalMissing: 12,
    fitsToday: fitsToday,
    later: later,
  ),
);

BulkDownloadsResult<StartBulkOutcome> _deferral409(int fitsToday, int later) =>
    BulkDownloadsFailure<StartBulkOutcome>(
      BulkDownloadsErrorCode.deferralNotAcknowledged,
      deferral: BulkDeferral(fitsToday: fitsToday, later: later),
    );

BulkSummary _summary(
  String id,
  BulkSource source,
  BulkState state, [
  int? version,
]) => BulkSummary(
      id: id,
      source: source,
      state: state,
      createdAt: null,
      itemCount: 1,
      downloadSummary: null,
      revision: null,
      version: version,
      wire: <String, Object?>{'id': id, 'state': state.wire},
    );

enum _Kind { liked, externalAlbum }

class _Harness {
  _Harness(this.container, this.bulk, this.polls, this.library);

  final ProviderContainer container;
  final _FakeBulkRepository bulk;
  final ManualPollScheduler polls;
  final FakeLibrarySavesRepository library;

  String? get toast => container.read(toastControllerProvider).message;
}

Map<String, dynamic> _providerRow(
  String videoId,
  String title,
  String? state,
) => <String, dynamic>{
  'video_id': videoId,
  'title': title,
  'artists': <dynamic>['AC/DC'],
  'album_title': 'Live Album',
  'duration_ms': 200000,
  'explicit': false,
  'download_state': ?state,
};

ExternalAlbumPage _albumPage({
  ActiveBulk? activeBulk,
  String? stateOfNine,
  bool supportsBulk = true,
}) =>
    ExternalAlbumPage.fromJson(<String, dynamic>{
      'album': <String, dynamic>{
        'browse_id': _browseId,
        'title': 'Live Album',
        'artists': <dynamic>['AC/DC'],
        'year': 1992,
      },
      'tracks': <dynamic>[
        _providerRow('vid-9aaaaaa', 'Nine', stateOfNine),
        _providerRow('vid-10bbbbb', 'Ten', null),
      ],
      'external': <String, dynamic>{'status': 'ok'},
      'track_list': <String, dynamic>{
        'kind': 'album',
        'supports_bulk_download': supportsBulk,
      },
      if (activeBulk != null)
        'active_bulk': <String, dynamic>{
          'id': activeBulk.id,
          'state': activeBulk.state.wire,
        },
    });

Future<_Harness> _pump(
  WidgetTester tester, {
  required MeloraShell shell,
  required _Kind kind,
  Set<Permission> permissions = const <Permission>{Permission.downloadsRequest},
  ActiveBulk? initialBulk,
  String? stateOfNine,
  bool supportsBulk = true,
}) async {
  tester.view.physicalSize = shell == MeloraShell.desktop
      ? const Size(1440, 4000)
      : const Size(412, 4000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final ManualPollScheduler polls = ManualPollScheduler();
  final FakeLibrarySavesRepository library = FakeLibrarySavesRepository(
    likedEntries: <LikedTrackEntry>[
      LikedTrackEntry(
        addedAt: DateTime.utc(2026, 10, 18),
        row: buildPlaylistEntry('i1', 't1').row,
      ),
    ],
  )
    ..likedActiveBulk = initialBulk
    ..likedSupportsBulkDownload = supportsBulk;
  final _FakeBulkRepository bulk = _FakeBulkRepository(
    (ActiveBulk? bulk) => library.likedActiveBulk = bulk,
  );
  final FakeExternalPageRepository pages = FakeExternalPageRepository(
    albumResult: ExternalPageSuccess<ExternalAlbumPage>(
      _albumPage(
        activeBulk: initialBulk,
        stateOfNine: stateOfNine,
        supportsBulk: supportsBulk,
      ),
    ),
  );
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        platformOverrideProvider.overrideWithValue(shell),
        sessionControllerProvider.overrideWith(() => _Session(permissions)),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        toastSchedulerProvider.overrideWithValue((_, _) {}),
        albumPollSchedulerProvider.overrideWithValue(polls.call),
        librarySavesRepositoryProvider.overrideWithValue(library),
        likedViewSortStoreProvider.overrideWithValue(FakeLikedViewSortStore()),
        bulkDownloadsRepositoryProvider.overrideWithValue(bulk),
        // La página de álbum externo lee las filas de descargas mientras hay
        // lote (Q2); aquí no interesan y no deben dejar temporizadores.
        downloadRowsRepositoryProvider.overrideWithValue(_NoDownloadRows()),
        serverDownloadsPollSchedulerProvider.overrideWithValue((_, _) {}),
        externalPageRepositoryProvider.overrideWithValue(pages),
        ...quietDownloadsSync,
      ],
      child: MaterialApp(
        theme: shell == MeloraShell.desktop
            ? MeloraTheme.desktop()
            : MeloraTheme.mobile(),
        home: Scaffold(
          body: kind == _Kind.liked
              ? SingleChildScrollView(
                  child: LikedSongsView(
                    shell: shell,
                    empty: const Text('empty'),
                    rowsBuilder: (items) => Column(
                      children: <Widget>[
                        for (final item in items) Text(item.track.id),
                      ],
                    ),
                  ),
                )
              : const ExternalAlbumScreen(browseId: _browseId),
        ),
      ),
    ),
  );
  for (int i = 0; i < 10; i++) {
    await tester.pump(const Duration(milliseconds: 100));
  }
  return _Harness(
    ProviderScope.containerOf(tester.element(find.byType(Scaffold).first)),
    bulk,
    polls,
    library,
  );
}

Finder _button(MeloraShell shell, String label) =>
    shell == MeloraShell.desktop ? find.text(label) : find.byTooltip(label);

Future<void> _settle(WidgetTester tester) async {
  for (int i = 0; i < 6; i++) {
    await tester.pump(const Duration(milliseconds: 100));
  }
}

Future<void> _tap(WidgetTester tester, Finder finder) async {
  await tester.tap(finder);
  await _settle(tester);
}

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    for (final _Kind kind in _Kind.values) {
      group('${shell.name} ${kind.name}:', () {
        final BulkSourceKind expectedKind = kind == _Kind.liked
            ? BulkSourceKind.liked
            : BulkSourceKind.externalAlbum;
        final String expectedId = kind == _Kind.liked ? 'liked' : _browseId;

        testWidgets('doble toque: una sola petición (y un solo preview)', (
          WidgetTester tester,
        ) async {
          final _Harness harness = await _pump(
            tester,
            shell: shell,
            kind: kind,
          );
          harness.bulk.gate = Completer<void>();

          await tester.tap(_button(shell, AppStrings.albumDownloadAll));
          await tester.pump();
          await tester.tap(
            _button(shell, AppStrings.albumDownloadAll),
            warnIfMissed: false,
          );
          await tester.pump();
          harness.bulk.gate!.complete();
          await _settle(tester);

          expect(harness.bulk.started, hasLength(1));
          expect(harness.bulk.started.single.id, expectedId);
          expect(
            harness.bulk.previewed.map((BulkSource s) => s.id),
            kind == _Kind.externalAlbum ? <String>[_browseId] : isEmpty,
          );
          expect(harness.toast, AppStrings.downloadAllRequested);
        });

        testWidgets('si el servidor no declara supports_bulk_download, no hay '
            'botón', (WidgetTester tester) async {
          await _pump(tester, shell: shell, kind: kind, supportsBulk: false);

          expect(_button(shell, AppStrings.albumDownloadAll), findsNothing);
        });

        testWidgets('cerrar sesión entre pedir y la respuesta: ni toast ni '
            'lote adoptado', (WidgetTester tester) async {
          final _Harness harness = await _pump(
            tester,
            shell: shell,
            kind: kind,
          );
          harness.bulk.gate = Completer<void>();

          await tester.tap(_button(shell, AppStrings.albumDownloadAll));
          await tester.pump();
          (harness.container.read(sessionControllerProvider.notifier)
                  as _Session)
              .changeUser(null);
          harness.bulk.gate!.complete();
          await _settle(tester);

          expect(harness.toast, isNull);
          expect(
            harness.container.read(externalAlbumBulkProvider(_browseId)),
            isNull,
          );
        });

        testWidgets(
          'Download all pide la lista y pasa a Cancel download, que cancela '
          'por el id del lote',
          (WidgetTester tester) async {
            final _Harness harness = await _pump(
              tester,
              shell: shell,
              kind: kind,
            );
            expect(_button(shell, AppStrings.albumDownloadAll), findsOneWidget);
            expect(
              _button(shell, AppStrings.albumCancelDownload),
              findsNothing,
            );

            await _tap(tester, _button(shell, AppStrings.albumDownloadAll));

            expect(harness.bulk.started, hasLength(1));
            expect(harness.bulk.started.single.kind, expectedKind);
            expect(harness.bulk.started.single.id, expectedId);
            expect(harness.bulk.acknowledgements, <bool>[false]);
            // Solo el álbum externo tiene tope diario y consulta el preview.
            expect(
              harness.bulk.previewed.map((BulkSource s) => s.id),
              kind == _Kind.externalAlbum ? <String>[_browseId] : isEmpty,
            );
            expect(harness.toast, AppStrings.downloadAllRequested);
            expect(
              _button(shell, AppStrings.albumCancelDownload),
              findsOneWidget,
            );
            expect(_button(shell, AppStrings.albumDownloadAll), findsNothing);

            await _tap(tester, _button(shell, AppStrings.albumCancelDownload));

            expect(harness.bulk.cancelled, <String>['bulk-1']);
            expect(harness.toast, AppStrings.downloadCancelled);
            expect(_button(shell, AppStrings.albumDownloadAll), findsOneWidget);
            expect(
              _button(shell, AppStrings.albumCancelDownload),
              findsNothing,
            );
          },
        );

        testWidgets('sin downloads.request no hay Download all', (
          WidgetTester tester,
        ) async {
          await _pump(
            tester,
            shell: shell,
            kind: kind,
            permissions: const <Permission>{},
          );

          expect(_button(shell, AppStrings.albumDownloadAll), findsNothing);
        });

        // Liked ya no sondea (M19 C8a); el álbum externo sí hasta C8b.
      if (kind == _Kind.externalAlbum) {
          testWidgets(
            'con lote activo sondea aunque ninguna fila esté viva, y deja de '
            'sondear cuando el lote termina',
            (WidgetTester tester) async {
              final _Harness harness = await _pump(
                tester,
                shell: shell,
                kind: kind,
                initialBulk: const ActiveBulk(
                  id: 'bulk-9',
                  state: BulkState.inProgress,
                ),
              );

              expect(
                _button(shell, AppStrings.albumCancelDownload),
                findsOneWidget,
              );
              expect(harness.polls.scheduled, isNotEmpty);

              // El lote termina en el servidor: el siguiente sondeo lo ve caído.
              harness.library.likedActiveBulk = null;
              harness.bulk.stateAfterGet = BulkState.completed;
              for (int i = 0; i < 4; i++) {
                harness.polls.fireAll();
                await _settle(tester);
              }
              final int ticksAfterEnd = harness.polls.scheduled.length;
              expect(
                _button(shell, AppStrings.albumDownloadAll),
                findsOneWidget,
              );
              expect(
                _button(shell, AppStrings.albumCancelDownload),
                findsNothing,
              );
              if (kind == _Kind.externalAlbum) {
                expect(harness.bulk.gets, everyElement('bulk-9'));
                expect(harness.bulk.gets, isNotEmpty);
              }

              // Ya sin lote, disparar los ticks viejos no programa ninguno más.
              harness.polls.fireAll();
              await _settle(tester);
              expect(harness.polls.scheduled.length, ticksAfterEnd);
            },
          );
        }
      });
    }

    group('${shell.name} aviso del tope diario (C5):', () {
      final Finder dialogTitle = find.text(AppStrings.bulkDeferralTitle);
      final Finder confirm = find.widgetWithText(
        PrimaryButton,
        AppStrings.bulkDeferralConfirm,
      );
      final Finder cancel = find.text(AppStrings.cancel);

      Future<_Harness> pumpExternal(WidgetTester tester) =>
          _pump(tester, shell: shell, kind: _Kind.externalAlbum);

      testWidgets('con later > 0 enseña los números del preview y Download '
          'pide con acknowledgeDeferral', (WidgetTester tester) async {
        final _Harness harness = await pumpExternal(tester);
        harness.bulk.previewResult = _preview(fitsToday: 7, later: 5);

        await _tap(tester, _button(shell, AppStrings.albumDownloadAll));

        expect(dialogTitle, findsOneWidget);
        expect(find.text(AppStrings.bulkDeferralMessage(7, 5)), findsOneWidget);
        expect(harness.bulk.started, isEmpty);

        await _tap(tester, confirm);

        expect(dialogTitle, findsNothing);
        expect(harness.bulk.started.single.id, _browseId);
        expect(harness.bulk.acknowledgements, <bool>[true]);
        expect(harness.toast, AppStrings.downloadAllRequested);
      });

      testWidgets('Cancel no llama a start', (WidgetTester tester) async {
        final _Harness harness = await pumpExternal(tester);
        harness.bulk.previewResult = _preview(fitsToday: 7, later: 5);

        await _tap(tester, _button(shell, AppStrings.albumDownloadAll));
        await _tap(tester, cancel);

        expect(dialogTitle, findsNothing);
        expect(harness.bulk.previewed, hasLength(1));
        expect(harness.bulk.started, isEmpty);
        expect(_button(shell, AppStrings.albumDownloadAll), findsOneWidget);
      });

      testWidgets('con later = 0 pide directo, sin aviso', (
        WidgetTester tester,
      ) async {
        final _Harness harness = await pumpExternal(tester);
        harness.bulk.previewResult = _preview(fitsToday: 12, later: 0);

        await _tap(tester, _button(shell, AppStrings.albumDownloadAll));

        expect(dialogTitle, findsNothing);
        expect(harness.bulk.acknowledgements, <bool>[false]);
      });

      testWidgets('con wouldJoin pide directo aunque later > 0', (
        WidgetTester tester,
      ) async {
        final _Harness harness = await pumpExternal(tester);
        harness.bulk.previewResult = _preview(
          wouldJoin: true,
          fitsToday: 7,
          later: 5,
        );

        await _tap(tester, _button(shell, AppStrings.albumDownloadAll));

        expect(dialogTitle, findsNothing);
        expect(harness.bulk.acknowledgements, <bool>[false]);
      });

      testWidgets('un 409 al pedir vuelve a enseñar el aviso con los números '
          'del 409 y reintenta con acknowledgeDeferral', (
        WidgetTester tester,
      ) async {
        final _Harness harness = await pumpExternal(tester);
        harness.bulk.previewResult = _preview(fitsToday: 12, later: 0);
        harness.bulk.startScript.add(_deferral409(3, 9));

        await _tap(tester, _button(shell, AppStrings.albumDownloadAll));

        expect(dialogTitle, findsOneWidget);
        expect(find.text(AppStrings.bulkDeferralMessage(3, 9)), findsOneWidget);
        expect(harness.bulk.acknowledgements, <bool>[false]);
        expect(harness.toast, isNull);

        await _tap(tester, confirm);

        expect(harness.bulk.acknowledgements, <bool>[false, true]);
        expect(harness.toast, AppStrings.downloadAllRequested);
      });

      testWidgets('si el preview falla, toast y no se pide nada', (
        WidgetTester tester,
      ) async {
        final _Harness harness = await pumpExternal(tester);
        harness.bulk.previewResult = const BulkDownloadsFailure<BulkPreview>(
          BulkDownloadsErrorCode.network,
        );

        await _tap(tester, _button(shell, AppStrings.albumDownloadAll));

        expect(harness.toast, AppStrings.downloadRequestFailed);
        expect(harness.bulk.started, isEmpty);
        expect(dialogTitle, findsNothing);
      });
    });

    testWidgets('${shell.name}: la fila del proveedor enseña su download_state', (
      WidgetTester tester,
    ) async {
      await _pump(
        tester,
        shell: shell,
        kind: _Kind.externalAlbum,
        stateOfNine: 'queued',
      );

      expect(
        find.text(
          '1 ${AppStrings.availabilityLabel(Availability.queued, MeloraShell.mobile)}',
        ),
        findsOneWidget,
      );
    });
  }

  group(
    'M19 C4i2: la respuesta de crear y cancelar sube el suelo de lotes',
    () {
      void lateChangedWithBulk(_Harness harness, int version) => harness
          .container
          .read(downloadSyncStoreProvider.notifier)
          .applyChanged(
            version: version,
            upserts: const <DownloadListRow>[],
            removed: const <RemovedDownloadRow>[],
            bulks: <Map<String, Object?>>[
              <String, Object?>{'id': 'bulk-1', 'state': 'stale'},
            ],
            summary: null,
          );

      testWidgets('crear con version 12: el lote entra y un changed v11 tardío '
          'se descarta para lotes', (WidgetTester tester) async {
        final _Harness harness = await _pump(
          tester,
          shell: MeloraShell.mobile,
          kind: _Kind.liked,
        );
        harness.bulk.responseVersion = 12;

        await _tap(
          tester,
          _button(MeloraShell.mobile, AppStrings.albumDownloadAll),
        );

        DownloadSyncState store = harness.container.read(
          downloadSyncStoreProvider,
        );
        expect(store.bulksFloor, 12);
        expect(store.bulks.single['id'], 'bulk-1');
        expect(store.bulks.single['state'], 'in_progress');

        lateChangedWithBulk(harness, 11);

        store = harness.container.read(downloadSyncStoreProvider);
        expect(store.bulksFloor, 12);
        expect(store.bulks.single['state'], 'in_progress');
      });

      testWidgets(
        'cancelar con version 14: sube el suelo y un changed v13 tardío '
        'no lo deshace',
        (WidgetTester tester) async {
          final _Harness harness = await _pump(
            tester,
            shell: MeloraShell.mobile,
            kind: _Kind.liked,
          );
          harness.bulk.responseVersion = 14;
          await _tap(
            tester,
            _button(MeloraShell.mobile, AppStrings.albumDownloadAll),
          );

          await _tap(
            tester,
            _button(MeloraShell.mobile, AppStrings.albumCancelDownload),
          );

          DownloadSyncState store = harness.container.read(
            downloadSyncStoreProvider,
          );
          expect(store.bulksFloor, 14);
          expect(store.bulks.single['state'], 'cancelled');

          lateChangedWithBulk(harness, 13);

          store = harness.container.read(downloadSyncStoreProvider);
          expect(store.bulks.single['state'], 'cancelled');
        },
      );

      testWidgets('un servidor sin version no rompe ni mueve el suelo', (
        WidgetTester tester,
      ) async {
        final _Harness harness = await _pump(
          tester,
          shell: MeloraShell.mobile,
          kind: _Kind.liked,
        );

        await _tap(
          tester,
          _button(MeloraShell.mobile, AppStrings.albumDownloadAll),
        );

        expect(harness.toast, AppStrings.downloadAllRequested);
        expect(
          harness.container.read(downloadSyncStoreProvider).bulksFloor,
          isNull,
        );
        expect(
          harness.container.read(downloadSyncStoreProvider).bulks.single['id'],
          'bulk-1',
          reason: 'sin version el lote entra, solo que sin suelo',
        );
      });

      testWidgets('sin version y con suelo previo, el lote se descarta', (
        WidgetTester tester,
      ) async {
        final _Harness harness = await _pump(
          tester,
          shell: MeloraShell.mobile,
          kind: _Kind.liked,
        );
        harness.bulk.responseVersion = 12;
        await _tap(
          tester,
          _button(MeloraShell.mobile, AppStrings.albumDownloadAll),
        );
        harness.bulk.responseVersion = null;

        await _tap(
          tester,
          _button(MeloraShell.mobile, AppStrings.albumCancelDownload),
        );

        final DownloadSyncState store = harness.container.read(
          downloadSyncStoreProvider,
        );
        expect(store.bulksFloor, 12);
        expect(store.bulks.single['state'], 'in_progress');
      });

      testWidgets('M19 C4j: cancelar sube tambien el suelo de filas y una '
          'lectura de filas anterior no las resucita; crear no lo toca', (
        WidgetTester tester,
      ) async {
        final _Harness harness = await _pump(
          tester,
          shell: MeloraShell.mobile,
          kind: _Kind.liked,
        );
        harness.bulk.responseVersion = 12;
        await _tap(
          tester,
          _button(MeloraShell.mobile, AppStrings.albumDownloadAll),
        );
        expect(
          harness.container.read(downloadSyncStoreProvider).rowsFloor,
          isNull,
          reason: 'crear un lote solo sube lotes',
        );

        harness.bulk.responseVersion = 14;
        await _tap(
          tester,
          _button(MeloraShell.mobile, AppStrings.albumCancelDownload),
        );

        final DownloadSyncStore store = harness.container.read(
          downloadSyncStoreProvider.notifier,
        );
        expect(harness.container.read(downloadSyncStoreProvider).rowsFloor, 14);
        final bool admitted = store.applySnapshot(
          version: 13,
          rows: <DownloadListRow>[
            const DownloadListRow(
              jobId: 'j1',
              trackId: 't1',
              variantKey: 'v1',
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
            ),
          ],
          summary: const DownloadRowsSummary(),
        );
        expect(admitted, isFalse);
        expect(harness.container.read(downloadSyncStoreProvider).rows, isEmpty);
      });
    },
  );
}

class _NoDownloadRows implements DownloadRowsRepository {
  @override
  Future<DownloadListResult> listDownloadRows({
    required String baseUrl,
  }) async => const DownloadListSuccess(
    DownloadListResponse(items: <DownloadInfoResponse>[], rows: []),
  );

  @override
  Future<DownloadSummaryResult> listDownloadSummary({
    required String baseUrl,
  }) => throw UnimplementedError();
}
