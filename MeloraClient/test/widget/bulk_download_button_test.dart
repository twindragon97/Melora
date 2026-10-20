// M14 C4a: «Download all» <-> «Cancel download» contra el servidor real, en
// playlist y álbum del catálogo, en las dos shells (`m14-download-all.md` §5).
//
// El doble del repositorio apunta cada llamada con su fuente y su id: una
// prueba que acepte cualquier argumento no demostraría que el botón pide la
// lista correcta.

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/bulk_downloads_repository.dart';
import 'package:melora_client/data/api/catalog_repository.dart';
import 'package:melora_client/data/api/catalog_result.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/data/api/playlists_repository.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/features/catalog/catalog_album_screen.dart';
import 'package:melora_client/features/detail/playlist_screen.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/server_catalog_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_catalog_repository.dart';
import '../support/fake_library_saves_repository.dart';
import '../support/fake_playlist_view_sort_store.dart';
import '../support/fake_playlists_repository.dart';
import '../support/fake_record_store.dart';
import '../support/playlist_download_fakes.dart';
import '../support/playlist_rows.dart';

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

  final Set<Permission> permissions;
  User? _user = _testUser;

  /// Cierra sesión (`null`) o cambia de usuario a mitad de una petición.
  void changeUser(User? user) {
    _user = user;
    state = build();
  }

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

/// Apunta cada llamada; `activeBulk` es la verdad del "servidor": `start` la
/// pone y `cancel` la quita, y las listas la leen al recargar.
class _FakeBulkRepository implements BulkDownloadsRepository {
  final List<BulkSource> started = <BulkSource>[];
  final List<String> cancelled = <String>[];
  ActiveBulk? activeBulk;
  BulkDownloadsResult<StartBulkOutcome>? startOverride;

  /// Si es `true`, `start` y `cancel` lanzan tras la espera.
  bool throwOnCall = false;

  /// Si no es `null`, `start` y `cancel` esperan a que se complete.
  Completer<void>? gate;

  @override
  Future<BulkDownloadsResult<StartBulkOutcome>> start({
    required String baseUrl,
    required BulkSource source,
    bool acknowledgeDeferral = false,
  }) async {
    started.add(source);
    await gate?.future;
    if (throwOnCall) {
      throw StateError('start fallido');
    }
    final BulkDownloadsResult<StartBulkOutcome>? scripted = startOverride;
    if (scripted != null) {
      return scripted;
    }
    activeBulk = const ActiveBulk(id: 'bulk-1', state: BulkState.inProgress);
    return BulkDownloadsSuccess<StartBulkOutcome>(
      BulkCreated(_summary('bulk-1', source)),
    );
  }

  @override
  Future<BulkDownloadsResult<BulkSummary>> cancel({
    required String baseUrl,
    required String bulkId,
  }) async {
    cancelled.add(bulkId);
    await gate?.future;
    if (throwOnCall) {
      throw StateError('cancel fallido');
    }
    activeBulk = null;
    return BulkDownloadsSuccess<BulkSummary>(
      _summary(
        bulkId,
        const BulkSource(kind: BulkSourceKind.unknown, id: ''),
        BulkState.cancelled,
      ),
    );
  }

  @override
  Future<BulkDownloadsResult<BulkPreview>> preview({
    required String baseUrl,
    required BulkSource source,
    bool acknowledgeDeferral = false,
  }) => throw UnimplementedError();

  @override
  Future<BulkDownloadsResult<List<BulkSummary>>> list({
    required String baseUrl,
  }) => throw UnimplementedError();

  @override
  Future<BulkDownloadsResult<BulkSummary>> get({
    required String baseUrl,
    required String bulkId,
  }) => throw UnimplementedError();
}

BulkSummary _summary(
  String id,
  BulkSource source, [
  BulkState state = BulkState.inProgress,
]) => BulkSummary(
  id: id,
  source: source,
  state: state,
  createdAt: null,
  itemCount: 1,
  downloadSummary: null,
  revision: null,
);

class _DetailPlaylists extends FakePlaylistsRepository {
  _DetailPlaylists(this.bulk, this.loads, {required this.supportsBulk});

  final _FakeBulkRepository bulk;
  final List<String> loads;
  final bool supportsBulk;

  @override
  Future<PlaylistsResult<PlaylistDetail>> get({
    required String baseUrl,
    required String playlistId,
  }) async {
    loads.add(playlistId);
    final PlaylistSummary summary = FakePlaylistsRepository.summary(
      playlistId,
      name: 'Gym mix',
    );
    return PlaylistsSuccess<PlaylistDetail>(
      PlaylistDetail(
        summary: summary,
        totalDurationMs: 180000,
        items: <PlaylistEntry>[buildPlaylistEntry('i1', 't1')],
        activeBulk: bulk.activeBulk,
        supportsBulkDownload: supportsBulk,
      ),
      revision: summary.revision,
    );
  }
}

enum _Kind { album, playlist }

class _Harness {
  _Harness(
    this.container,
    this.bulk,
    this.polls,
    this.loads,
    this.albumGates,
  );

  /// Detiene la respuesta de `getAlbum` de los ids que tengan puerta.
  final Map<String, Completer<void>> albumGates;
  final ProviderContainer container;
  final List<String> loads;
  final _FakeBulkRepository bulk;
  final ManualPollScheduler polls;

  String? get toast => container.read(toastControllerProvider).message;
}

Future<_Harness> _pump(
  WidgetTester tester, {
  required MeloraShell shell,
  required _Kind kind,
  Set<Permission> permissions = const <Permission>{Permission.downloadsRequest},
  ActiveBulk? initialBulk,
  bool supportsBulk = true,
}) async {
  tester.view.physicalSize = shell == MeloraShell.desktop
      ? const Size(1440, 4000)
      : const Size(412, 4000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final _FakeBulkRepository bulk = _FakeBulkRepository()
    ..activeBulk = initialBulk;
  final ManualPollScheduler polls = ManualPollScheduler();
  final List<String> loads = <String>[];
  final Map<String, Completer<void>> albumGates = <String, Completer<void>>{};
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        platformOverrideProvider.overrideWithValue(shell),
        sessionControllerProvider.overrideWith(() => _Session(permissions)),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        toastSchedulerProvider.overrideWithValue((_, _) {}),
        albumPollSchedulerProvider.overrideWithValue(polls.call),
        librarySavesRepositoryProvider.overrideWithValue(
          FakeLibrarySavesRepository(),
        ),
        listenOutboxStoreProvider.overrideWithValue(FakeRecordStore()),
        playlistViewSortStoreProvider.overrideWithValue(
          FakePlaylistViewSortStore(),
        ),
        bulkDownloadsRepositoryProvider.overrideWithValue(bulk),
        playlistsRepositoryProvider.overrideWithValue(
          _DetailPlaylists(bulk, loads, supportsBulk: supportsBulk),
        ),
        catalogRepositoryProvider.overrideWithValue(
          FakeCatalogRepository(
            getAlbumHandler:
                ({required String baseUrl, required String albumId}) async {
                  loads.add(albumId);
                  await albumGates[albumId]?.future;
                  return AlbumDetailSuccess(
                    buildAlbumDetailResponse(
                      id: albumId,
                      supportsBulkDownload: supportsBulk,
                      activeBulk: bulk.activeBulk,
                    ),
                  );
                },
          ),
        ),
      ],
      child: MaterialApp(
        theme: shell == MeloraShell.desktop
            ? MeloraTheme.desktop()
            : MeloraTheme.mobile(),
        home: Scaffold(
          body: kind == _Kind.album
              ? const CatalogAlbumScreen(albumId: 'album-A')
              : const PlaylistScreen(playlistId: 'pl-1'),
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
    loads,
    albumGates,
  );
}

Finder _button(MeloraShell shell, String label) =>
    shell == MeloraShell.desktop ? find.text(label) : find.byTooltip(label);

Future<void> _tap(WidgetTester tester, Finder finder) async {
  await tester.tap(finder);
  for (int i = 0; i < 6; i++) {
    await tester.pump(const Duration(milliseconds: 100));
  }
}

/// Pulsa y recoge los errores asíncronos sin tratar que escapan del toque (el
/// botón no los captura): la prueba afirma que, aun así, el botón se reactiva.
Future<List<Object>> _tapCollectingErrors(
  WidgetTester tester,
  Finder finder,
) async {
  final List<Object> errors = <Object>[];
  await runZonedGuarded(() => _tap(tester, finder), (Object error, _) {
    errors.add(error);
  });
  return errors;
}

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    for (final _Kind kind in _Kind.values) {
      group('${shell.name} ${kind.name}:', () {
        final BulkSourceKind expectedKind = kind == _Kind.album
            ? BulkSourceKind.album
            : BulkSourceKind.playlist;
        final String expectedId = kind == _Kind.album ? 'album-A' : 'pl-1';

        testWidgets('doble toque en Download all: una sola petición', (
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
          for (int i = 0; i < 6; i++) {
            await tester.pump(const Duration(milliseconds: 100));
          }

          expect(harness.bulk.started, hasLength(1));
          expect(harness.bulk.started.single.id, expectedId);
          expect(harness.toast, AppStrings.downloadAllRequested);
        });

        testWidgets('una excepción en start reactiva el botón', (
          WidgetTester tester,
        ) async {
          final _Harness harness = await _pump(
            tester,
            shell: shell,
            kind: kind,
          );
          harness.bulk.throwOnCall = true;

          final List<Object> errors = <Object>[
            ...await _tapCollectingErrors(
              tester,
              _button(shell, AppStrings.albumDownloadAll),
            ),
            ...await _tapCollectingErrors(
              tester,
              _button(shell, AppStrings.albumDownloadAll),
            ),
          ];

          expect(errors, everyElement(isA<StateError>()));
          expect(errors, hasLength(2));

          expect(harness.bulk.started, hasLength(2));
        });

        testWidgets('una excepción en cancel reactiva el botón', (
          WidgetTester tester,
        ) async {
          final _Harness harness = await _pump(
            tester,
            shell: shell,
            kind: kind,
            initialBulk: const ActiveBulk(
              id: 'bulk-9',
              state: BulkState.inProgress,
            ),
          );
          harness.bulk.throwOnCall = true;
          final List<Object> errors = <Object>[
            ...await _tapCollectingErrors(
              tester,
              _button(shell, AppStrings.albumCancelDownload),
            ),
            ...await _tapCollectingErrors(
              tester,
              _button(shell, AppStrings.albumCancelDownload),
            ),
          ];
          expect(errors, everyElement(isA<StateError>()));
          expect(errors, hasLength(2));

          expect(harness.bulk.cancelled, <String>['bulk-9', 'bulk-9']);
        });

        testWidgets('cerrar sesión entre cancelar y la respuesta: ni toast '
            'ni refresco', (WidgetTester tester) async {
          final _Harness harness = await _pump(
            tester,
            shell: shell,
            kind: kind,
            initialBulk: const ActiveBulk(
              id: 'bulk-9',
              state: BulkState.inProgress,
            ),
          );
          final int loadsBefore = harness.loads.length;
          harness.bulk.gate = Completer<void>();

          await tester.tap(_button(shell, AppStrings.albumCancelDownload));
          await tester.pump();
          (harness.container.read(sessionControllerProvider.notifier)
                  as _Session)
              .changeUser(null);
          harness.bulk.gate!.complete();
          for (int i = 0; i < 6; i++) {
            await tester.pump(const Duration(milliseconds: 100));
          }

          expect(harness.bulk.cancelled, <String>['bulk-9']);
          expect(harness.toast, isNull);
          expect(harness.loads.length, loadsBefore);
        });

        testWidgets('salir de la pantalla entre pedir y la respuesta: el '
            'aviso y el refresco siguen', (WidgetTester tester) async {
          final _Harness harness = await _pump(
            tester,
            shell: shell,
            kind: kind,
          );
          final int loadsBefore = harness.loads.length;
          harness.bulk.gate = Completer<void>();

          await tester.tap(_button(shell, AppStrings.albumDownloadAll));
          await tester.pump();
          // Sustituye la ruta: la pantalla del botón se desmonta.
          unawaited(
            Navigator.of(
              tester.element(find.byType(Scaffold).first),
            ).pushReplacement(
              MaterialPageRoute<void>(
                builder: (_) => const Scaffold(body: SizedBox()),
              ),
            ),
          );
          for (int i = 0; i < 6; i++) {
            await tester.pump(const Duration(milliseconds: 100));
          }
          expect(_button(shell, AppStrings.albumDownloadAll), findsNothing);
          harness.bulk.gate!.complete();
          for (int i = 0; i < 6; i++) {
            await tester.pump(const Duration(milliseconds: 100));
          }

          expect(tester.takeException(), isNull);
          expect(harness.bulk.started, hasLength(1));
          expect(harness.toast, AppStrings.downloadAllRequested);
          expect(harness.loads.length, greaterThan(loadsBefore));
        });

        if (kind == _Kind.album) {
          testWidgets('abrir otro álbum antes de la respuesta: el hueco '
              'compartido sigue siendo el nuevo y no se recarga el viejo', (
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
            unawaited(
              Navigator.of(
                tester.element(find.byType(Scaffold).first),
              ).pushReplacement(
                MaterialPageRoute<void>(
                  builder: (_) =>
                      const Scaffold(body: CatalogAlbumScreen(albumId: 'album-B')),
                ),
              ),
            );
            for (int i = 0; i < 10; i++) {
              await tester.pump(const Duration(milliseconds: 100));
            }
            expect(harness.loads, contains('album-B'));
            final int loadsOfAAfterOpeningB = harness.loads
                .where((String id) => id == 'album-A')
                .length;
            harness.bulk.gate!.complete();
            for (int i = 0; i < 6; i++) {
              await tester.pump(const Duration(milliseconds: 100));
            }

            expect(tester.takeException(), isNull);
            expect(
              harness.loads.where((String id) => id == 'album-A').length,
              loadsOfAAfterOpeningB,
            );
            expect(
              harness.container
                  .read(serverCatalogControllerProvider)
                  .albumDetailAlbum
                  ?.id,
              'album-B',
            );
            expect(harness.toast, AppStrings.downloadAllRequested);
          });
        }

        if (kind == _Kind.album) {
          testWidgets('otro álbum aún cargando cuando llega la respuesta: no '
              'se recarga el viejo y el nuevo termina pintándose', (
            WidgetTester tester,
          ) async {
            final _Harness harness = await _pump(
              tester,
              shell: shell,
              kind: kind,
            );
            harness.bulk.gate = Completer<void>();
            harness.albumGates['album-B'] = Completer<void>();

            await tester.tap(_button(shell, AppStrings.albumDownloadAll));
            await tester.pump();
            unawaited(
              Navigator.of(
                tester.element(find.byType(Scaffold).first),
              ).pushReplacement(
                MaterialPageRoute<void>(
                  builder: (_) =>
                      const Scaffold(body: CatalogAlbumScreen(albumId: 'album-B')),
                ),
              ),
            );
            for (int i = 0; i < 10; i++) {
              await tester.pump(const Duration(milliseconds: 100));
            }
            // B está pedido y su respuesta retenida: el hueco aún guarda A.
            expect(harness.loads, contains('album-B'));
            expect(
              harness.container
                  .read(serverCatalogControllerProvider)
                  .albumDetailAlbum
                  ?.id,
              'album-A',
            );
            final int loadsOfAWhileBLoads = harness.loads
                .where((String id) => id == 'album-A')
                .length;

            harness.bulk.gate!.complete();
            for (int i = 0; i < 6; i++) {
              await tester.pump(const Duration(milliseconds: 100));
            }
            expect(
              harness.loads.where((String id) => id == 'album-A').length,
              loadsOfAWhileBLoads,
            );

            harness.albumGates['album-B']!.complete();
            for (int i = 0; i < 6; i++) {
              await tester.pump(const Duration(milliseconds: 100));
            }
            expect(tester.takeException(), isNull);
            expect(
              harness.container
                  .read(serverCatalogControllerProvider)
                  .albumDetailAlbum
                  ?.id,
              'album-B',
            );
          });
        }

        testWidgets('doble toque en Cancel download: una sola cancelación', (
          WidgetTester tester,
        ) async {
          final _Harness harness = await _pump(
            tester,
            shell: shell,
            kind: kind,
            initialBulk: const ActiveBulk(
              id: 'bulk-9',
              state: BulkState.inProgress,
            ),
          );
          harness.bulk.gate = Completer<void>();

          await tester.tap(_button(shell, AppStrings.albumCancelDownload));
          await tester.pump();
          await tester.tap(
            _button(shell, AppStrings.albumCancelDownload),
            warnIfMissed: false,
          );
          await tester.pump();
          harness.bulk.gate!.complete();
          for (int i = 0; i < 6; i++) {
            await tester.pump(const Duration(milliseconds: 100));
          }

          expect(harness.bulk.cancelled, <String>['bulk-9']);
          expect(harness.toast, AppStrings.downloadCancelled);
        });

        testWidgets('si el servidor no declara supports_bulk_download, no hay '
            'botón (D-221)', (WidgetTester tester) async {
          await _pump(tester, shell: shell, kind: kind, supportsBulk: false);

          expect(_button(shell, AppStrings.albumDownloadAll), findsNothing);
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

        testWidgets('nothing_missing avisa y no cambia el botón', (
          WidgetTester tester,
        ) async {
          final _Harness harness = await _pump(
            tester,
            shell: shell,
            kind: kind,
          );
          harness.bulk.startOverride =
              const BulkDownloadsSuccess<StartBulkOutcome>(
                BulkNothingMissing(null),
              );

          await _tap(tester, _button(shell, AppStrings.albumDownloadAll));

          expect(harness.bulk.started.single.id, expectedId);
          expect(harness.toast, AppStrings.downloadAllNothingMissing);
          expect(_button(shell, AppStrings.albumDownloadAll), findsOneWidget);
        });

        testWidgets('un fallo de red avisa con el texto de error', (
          WidgetTester tester,
        ) async {
          final _Harness harness = await _pump(
            tester,
            shell: shell,
            kind: kind,
          );
          harness.bulk.startOverride =
              const BulkDownloadsFailure<StartBulkOutcome>(
                BulkDownloadsErrorCode.network,
              );

          await _tap(tester, _button(shell, AppStrings.albumDownloadAll));

          expect(harness.toast, AppStrings.downloadRequestFailed);
          expect(_button(shell, AppStrings.albumDownloadAll), findsOneWidget);
        });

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

        testWidgets(
          'con lote activo sondea aunque ninguna fila esté viva, y deja de '
          'sondear al caer active_bulk',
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
            harness.bulk.activeBulk = null;
            final int ticksBefore = harness.polls.scheduled.length;
            harness.polls.fireLast();
            for (int i = 0; i < 6; i++) {
              await tester.pump(const Duration(milliseconds: 100));
            }

            expect(_button(shell, AppStrings.albumDownloadAll), findsOneWidget);
            expect(harness.polls.scheduled.length, ticksBefore);
          },
        );
      });
    }
  }
}
