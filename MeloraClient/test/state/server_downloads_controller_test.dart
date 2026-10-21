// Controlador real de descargas (M14 C2): sondeo con visibilidad y ciclo de
// vida, reinicio por sesion, insignia y acciones.

import 'dart:async';

import 'package:flutter/widgets.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/data/api/downloads_repository.dart';
import 'package:melora_client/data/api/downloads_responses.dart';
import 'package:melora_client/data/api/realtime_channel.dart';
import 'package:melora_client/state/download_sync_store.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/state/server_downloads_controller.dart';
import 'package:melora_client/state/sync_fallback_policy.dart';
import 'package:melora_client/state/session_controller.dart';

import '../support/fake_signed_in_session.dart';
import '../support/playlist_download_fakes.dart' show ManualPollScheduler;

DownloadListRow _row(
  String? jobId,
  DownloadRowState rowState, {
  String? trackId = 't1',
  String? variantKey = 'v1',
}) => DownloadListRow(
  jobId: jobId,
  trackId: trackId,
  variantKey: variantKey,
  state: rowState.name,
  rowState: rowState,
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

class _FakeDownloads
    implements
        DownloadRowsRepository,
        DownloadsRepository,
        DownloadRetryRepository {
  List<DownloadListRow> rows = <DownloadListRow>[];
  DownloadListResult? forced;
  int? version;
  DownloadRowsSummary? rootSummary;

  /// Si no es null, cada lectura de filas espera a que la prueba la complete.
  List<Completer<DownloadListResult>>? held;
  DownloadRowsSummary summary = const DownloadRowsSummary();
  int? summaryVersion;
  final List<String> rowReads = <String>[];
  final List<String> summaryReads = <String>[];
  final List<String> cancelled = <String>[];
  final List<Map<String, String>> retried = <Map<String, String>>[];

  /// `version` que traen las respuestas de cancelar y de reintentar.
  int? cancelVersion;
  int? retryVersion;

  /// Si no es null, cancelar y reintentar esperan a que se complete.
  Completer<void>? actionGate;

  @override
  Future<DownloadListResult> listDownloadRows({required String baseUrl}) async {
    rowReads.add(baseUrl);
    final List<Completer<DownloadListResult>>? gate = held;
    if (gate != null) {
      final Completer<DownloadListResult> pending =
          Completer<DownloadListResult>();
      gate.add(pending);
      return pending.future;
    }
    return forced ??
        DownloadListSuccess(
          DownloadListResponse(
            items: const <DownloadInfoResponse>[],
            rows: rows,
            version: version,
            summary: rootSummary,
          ),
        );
  }

  @override
  Future<DownloadSummaryResult> listDownloadSummary({
    required String baseUrl,
  }) async {
    summaryReads.add(baseUrl);
    return DownloadSummarySuccess(summary, version: summaryVersion);
  }

  @override
  Future<DownloadListResult> listDownloads({required String baseUrl}) =>
      throw StateError('el controlador usa la vista rows, no la por defecto');

  @override
  Future<CancelDownloadResult> cancelDownload({
    required String baseUrl,
    required String jobId,
  }) async {
    expect(baseUrl, 'http://melora.test');
    cancelled.add(jobId);
    await actionGate?.future;
    return CancelDownloadSuccess(
      CancelDownloadResponse(result: 'cancelled', version: cancelVersion),
    );
  }

  @override
  Future<RequestDownloadResult> requestDownload({
    required String baseUrl,
    required String trackId,
    required String variantKey,
    required String origin,
  }) => throw StateError('el reintento no usa requestDownload');

  @override
  Future<RequestDownloadResult> retryFailedDownload({
    required String baseUrl,
    required String trackId,
    required String variantKey,
    required String origin,
  }) async {
    expect(baseUrl, 'http://melora.test');
    expect(origin, explicitDownloadOrigin);
    retried.add(<String, String>{'track': trackId, 'variant': variantKey});
    await actionGate?.future;
    return RequestDownloadSuccess(
      RequestDownloadResponse(
        result: DownloadResult.created,
        version: retryVersion,
      ),
    );
  }
}

void main() {
  final TestWidgetsFlutterBinding binding =
      TestWidgetsFlutterBinding.ensureInitialized();

  late _FakeDownloads repo;
  late ManualPollScheduler scheduler;

  ProviderContainer build({
    MeloraShell shell = MeloraShell.desktop,
    bool visible = true,
  }) {
    FakeSignedInSession.userId = 'user-a';
    final ProviderContainer container = ProviderContainer(
      overrides: [
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        downloadsRepositoryProvider.overrideWithValue(repo),
        downloadRowsRepositoryProvider.overrideWithValue(repo),
        downloadRetryRepositoryProvider.overrideWithValue(repo),
        serverDownloadsPollSchedulerProvider.overrideWithValue(scheduler.call),
        platformOverrideProvider.overrideWithValue(shell),
        realtimeChannelControllerProvider.overrideWith(_FakeChannel.new),
      ],
    );
    addTearDown(container.dispose);
    container.listen(syncFallbackPolicyProvider, (_, _) {});
    if (visible) {
      container.read(downloadsVisibleProvider.notifier).setVisible(true);
    }
    return container;
  }

  /// Un widget escuchando: lo que hacen la pantalla y las insignias.
  ProviderSubscription<ServerDownloadsState> showRows(
    ProviderContainer container,
  ) => container.listen<ServerDownloadsState>(
    serverDownloadsProvider,
    (_, _) {},
  );

  /// Solo una insignia de shell escuchando.
  ProviderSubscription<int> showBadge(ProviderContainer container) =>
      container.listen<int>(serverDownloadsBadgeProvider, (_, _) {});

  setUp(() {
    repo = _FakeDownloads();
    scheduler = ManualPollScheduler();
  });

  tearDown(() {
    binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
  });

  test(
    'visible: carga en el acto y la insignia cuenta descargando + cola + matching',
    () async {
      repo.rows = <DownloadListRow>[
        _row('j1', DownloadRowState.downloading),
        _row('j2', DownloadRowState.queued),
        _row(null, DownloadRowState.queued, trackId: null, variantKey: null),
        _row(null, DownloadRowState.needsPick, trackId: null, variantKey: null),
        _row('j3', DownloadRowState.failed),
      ];
      final ProviderContainer container = build();
      final ProviderSubscription<ServerDownloadsState> rows = showRows(
        container,
      );
      await pumpEventQueue();

      expect(repo.rowReads, <String>['http://melora.test']);
      final ServerDownloadsState state = rows.read();
      expect(state.isLoaded, isTrue);
      expect(state.needsPick, hasLength(1));
      expect(state.failed, hasLength(1));
      expect(scheduler.scheduled, hasLength(1));
    },
  );

  test(
    'insignia sola: pide view=summary, nunca las filas; cifra = descargando + cola + matching',
    () async {
      repo.summary = const DownloadRowsSummary(
        downloading: 2,
        queued: 3,
        matching: 4,
        needsPick: 5,
        failed: 6,
      );
      final ProviderContainer container = build();
      final ProviderSubscription<int> badge = showBadge(container);
      expect(badge.read(), 0);
      await pumpEventQueue();
      scheduler.fireLast();
      await pumpEventQueue();

      expect(badge.read(), 9);
      expect(repo.summaryReads, hasLength(2));
      expect(repo.rowReads, isEmpty, reason: 'las filas solo con la pantalla');
    },
  );

  test(
    'la pantalla de Descargas visible pide las filas; al salir, ya no',
    () async {
      final ProviderContainer container = build();
      showBadge(container);
      final ProviderSubscription<ServerDownloadsState> rows = showRows(
        container,
      );
      await pumpEventQueue();
      expect(repo.rowReads, hasLength(1));
      expect(repo.summaryReads, hasLength(1));

      rows.close();
      await pumpEventQueue();
      scheduler.fireAll();
      await pumpEventQueue();
      expect(repo.rowReads, hasLength(1), reason: 'sin pantalla no hay filas');
      expect(
        repo.summaryReads.length,
        greaterThan(1),
        reason: 'la insignia sigue',
      );
    },
  );

  test(
    'sondeo: cada vencimiento pide otra vez; con filas vivas va mas rapido',
    () async {
      repo.rows = <DownloadListRow>[_row('j1', DownloadRowState.downloading)];
      final ProviderContainer container = build();
      showRows(container);
      await pumpEventQueue();
      expect(scheduler.scheduled.last.delay, kFallbackIntervalInFlight);

      repo.rows = <DownloadListRow>[];
      scheduler.fireLast();
      await pumpEventQueue();
      expect(repo.rowReads, hasLength(2));
      expect(scheduler.scheduled.last.delay, kFallbackIntervalIdle);
    },
  );

  test('error: conserva la lista, marca error y alarga la espera', () async {
    repo.rows = <DownloadListRow>[_row('j1', DownloadRowState.queued)];
    final ProviderContainer container = build();
    showRows(container);
    await pumpEventQueue();

    repo.forced = const DownloadListFailure(DownloadsErrorCode.network);
    scheduler.fireLast();
    await pumpEventQueue();
    final ServerDownloadsState state = container.read(serverDownloadsProvider);
    expect(state.hasError, isTrue);
    expect(state.rows, hasLength(1));
    final Duration first = scheduler.scheduled.last.delay;
    expect(first, greaterThan(kDownloadsIdlePollInterval));

    scheduler.fireLast();
    await pumpEventQueue();
    expect(scheduler.scheduled.last.delay, greaterThan(first));
  });

  test(
    'sin nadie mirando no se sondea; al soltar el ultimo, se detiene',
    () async {
      final ProviderContainer container = build();
      await pumpEventQueue();
      expect(repo.rowReads, isEmpty, reason: 'nadie lo ha escuchado');

      final ProviderSubscription<ServerDownloadsState> badge = showRows(
        container,
      );
      await pumpEventQueue();
      expect(repo.rowReads, hasLength(1));

      badge.close();
      await pumpEventQueue();
      scheduler.fireAll();
      await pumpEventQueue();
      expect(
        repo.rowReads,
        hasLength(1),
        reason: 'el temporizador viejo no lee',
      );
    },
  );

  group('ciclo de vida', () {
    test(
      'escritorio: inactive no pausa; hidden pausa y resumed lee ya',
      () async {
        final ProviderContainer container = build();
        showRows(container);
        await pumpEventQueue();
        expect(repo.rowReads, hasLength(1));

        binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
        scheduler.fireLast();
        await pumpEventQueue();
        expect(repo.rowReads, hasLength(2), reason: 'inactive no pausa aqui');

        binding.handleAppLifecycleStateChanged(AppLifecycleState.hidden);
        scheduler.fireAll();
        await pumpEventQueue();
        expect(repo.rowReads, hasLength(2), reason: 'hidden pausa');

        binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
        await pumpEventQueue();
        expect(repo.rowReads, hasLength(3), reason: 'al reanudar lee ya');
      },
    );

    test('movil: inactive ya pausa', () async {
      final ProviderContainer container = build(shell: MeloraShell.mobile);
      showRows(container);
      await pumpEventQueue();
      expect(repo.rowReads, hasLength(1));

      binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
      scheduler.fireAll();
      await pumpEventQueue();
      expect(repo.rowReads, hasLength(1));

      binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      await pumpEventQueue();
      expect(repo.rowReads, hasLength(2));
    });

    test('pausar y reanudar no deja dos cadenas de sondeo', () async {
      final ProviderContainer container = build();
      showRows(container);
      await pumpEventQueue();
      binding.handleAppLifecycleStateChanged(AppLifecycleState.hidden);
      binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      await pumpEventQueue();
      final int afterResume = repo.rowReads.length;

      scheduler.scheduled.first.fire();
      await pumpEventQueue();
      expect(repo.rowReads, hasLength(afterResume), reason: 'token viejo');
    });
  });

  test('refresh con una lectura en vuelo: la lectura vieja que termina despues '
      'no pisa la nueva (R1d-L1)', () async {
    repo.held = <Completer<DownloadListResult>>[];
    final ProviderContainer container = build();
    showRows(container);
    await pumpEventQueue();
    expect(repo.held, hasLength(1), reason: 'sondeo A en vuelo');

    final Future<void> refreshed = container
        .read(serverDownloadsProvider.notifier)
        .refresh();
    await pumpEventQueue();
    expect(repo.held, hasLength(2), reason: 'lectura B tras refresh');

    DownloadListSuccess listing(List<DownloadListRow> rows) =>
        DownloadListSuccess(
          DownloadListResponse(
            items: const <DownloadInfoResponse>[],
            rows: rows,
          ),
        );
    // B (la nueva) ve la fila cancelada ausente; A (la vieja) aun la trae.
    repo.held![1].complete(listing(<DownloadListRow>[]));
    await refreshed;
    repo.held![0].complete(
      listing(<DownloadListRow>[_row('j1', DownloadRowState.downloading)]),
    );
    await pumpEventQueue();

    expect(container.read(serverDownloadsProvider).rows, isEmpty);
  });

  test(
    'cambio de sesion: el segundo usuario no ve las filas del primero',
    () async {
      repo.rows = <DownloadListRow>[_row('j1', DownloadRowState.downloading)];
      final ProviderContainer container = build();
      final ProviderSubscription<int> badge = showBadge(container);
      final ProviderSubscription<ServerDownloadsState> rows = showRows(
        container,
      );
      repo.summary = const DownloadRowsSummary(downloading: 1);
      await pumpEventQueue();
      expect(badge.read(), 1);
      expect(rows.read().rows, hasLength(1));

      final FakeSignedInSession session =
          container.read(sessionControllerProvider.notifier)
              as FakeSignedInSession;
      repo.rows = <DownloadListRow>[];
      repo.summary = const DownloadRowsSummary();
      container.invalidate(serverDownloadsProvider);
      container.invalidate(serverDownloadsSummaryProvider);
      session.signInAs('user-b');
      await pumpEventQueue();

      expect(badge.read(), 0);
      expect(container.read(serverDownloadsProvider).rows, isEmpty);
    },
  );

  test('cancel: solo con job_id; una fila sin job no sale a la red', () async {
    final ProviderContainer container = build();
    showRows(container);
    await pumpEventQueue();
    final ServerDownloadsController controller = container.read(
      serverDownloadsProvider.notifier,
    );

    final bool noJob = await controller.cancel(
      _row(null, DownloadRowState.queued, trackId: null, variantKey: null),
    );
    expect(noJob, isFalse);
    expect(repo.cancelled, isEmpty);

    final bool withJob = await controller.cancel(
      _row('j9', DownloadRowState.downloading),
    );
    expect(withJob, isTrue);
    expect(repo.cancelled, <String>['j9']);
    expect(repo.rowReads.length, greaterThan(1), reason: 'refresca');
  });

  test('retry: solo fallidas con pista y variante', () async {
    final ProviderContainer container = build();
    showRows(container);
    await pumpEventQueue();
    final ServerDownloadsController controller = container.read(
      serverDownloadsProvider.notifier,
    );

    expect(
      await controller.retry(_row('j1', DownloadRowState.queued)),
      isFalse,
    );
    expect(
      await controller.retry(
        _row('j1', DownloadRowState.failed, variantKey: null),
      ),
      isFalse,
    );
    expect(repo.retried, isEmpty);

    expect(await controller.retry(_row('j1', DownloadRowState.failed)), isTrue);
    expect(repo.retried, <Map<String, String>>[
      <String, String>{'track': 't1', 'variant': 'v1'},
    ]);
  });

  group('M19 C4a: almacen y cadencia', () {
    test(
      'una lectura con version 7 deja el suelo en 7 y las filas en orden',
      () async {
        repo.version = 7;
        repo.rows = <DownloadListRow>[
          _row('j2', DownloadRowState.queued, trackId: 't2'),
          _row('j1', DownloadRowState.downloading),
          _row('j3', DownloadRowState.failed, trackId: 't3'),
        ];
        final ProviderContainer container = build();
        container.read(downloadSyncStoreProvider);
        showRows(container);
        await pumpEventQueue();

        final DownloadSyncState store = container.read(
          downloadSyncStoreProvider,
        );
        expect(store.rowsFloor, 7);
        expect(store.rows.values.map((DownloadListRow r) => r.jobId), <String?>[
          'j2',
          'j1',
          'j3',
        ]);
        expect(store.summary.downloading, 1);
        expect(store.summary.queued, 1);
        expect(store.summary.failed, 1);
      },
    );

    test(
      'canal abierto: el siguiente sondeo es a 30 s aunque haya algo en vuelo',
      () async {
        repo.rows = <DownloadListRow>[_row('j1', DownloadRowState.downloading)];
        final ProviderContainer container = build();
        (container.read(realtimeChannelControllerProvider.notifier)
                as _FakeChannel)
            .set(const RealtimeOpen());
        showRows(container);
        await pumpEventQueue();
        expect(scheduler.scheduled.last.delay, kFallbackIntervalChannelOpen);
      },
    );

    test('canal abierto y un error: la siguiente nunca baja de 30 s', () async {
      repo.rows = <DownloadListRow>[_row('j1', DownloadRowState.queued)];
      final ProviderContainer container = build();
      (container.read(realtimeChannelControllerProvider.notifier)
              as _FakeChannel)
          .set(const RealtimeOpen());
      showRows(container);
      await pumpEventQueue();

      repo.forced = const DownloadListFailure(DownloadsErrorCode.network);
      scheduler.fireLast();
      await pumpEventQueue();
      expect(container.read(serverDownloadsProvider).hasError, isTrue);
      expect(
        scheduler.scheduled.last.delay,
        greaterThanOrEqualTo(kFallbackIntervalChannelOpen),
      );
    });

    test(
      'R14-M3: canal abierto con foto, montar no lee y sale cargado',
      () async {
        final ProviderContainer container = build();
        (container.read(realtimeChannelControllerProvider.notifier)
                as _FakeChannel)
            .set(const RealtimeOpen());
        container
            .read(downloadSyncStoreProvider.notifier)
            .applySnapshot(
              version: 4,
              rows: <DownloadListRow>[_row('j1', DownloadRowState.queued)],
              summary: const DownloadRowsSummary(queued: 1),
            );
        final ProviderSubscription<ServerDownloadsState> rows = showRows(
          container,
        );
        await pumpEventQueue();

        expect(repo.rowReads, isEmpty);
        expect(rows.read().isLoaded, isTrue);
        expect(rows.read().rows, hasLength(1));
        expect(
          scheduler.scheduled.last.delay,
          kFallbackIntervalChannelOpen,
          reason: 'el respaldo sigue programado',
        );
      },
    );

    test('R14-M3: sin canal, aunque haya foto, monta leyendo', () async {
      final ProviderContainer container = build();
      container
          .read(downloadSyncStoreProvider.notifier)
          .applySnapshot(
            version: 4,
            rows: <DownloadListRow>[_row('j1', DownloadRowState.queued)],
            summary: const DownloadRowsSummary(queued: 1),
          );
      showRows(container);
      await pumpEventQueue();

      expect(repo.rowReads, hasLength(1));
    });

    test('sin intervalo no se programa; al tenerlo, lee ya', () async {
      final ProviderContainer container = build(visible: false);
      showRows(container);
      await pumpEventQueue();
      expect(repo.rowReads, hasLength(1), reason: 'la lectura inicial');
      expect(scheduler.scheduled, isEmpty);

      container.read(downloadsVisibleProvider.notifier).setVisible(true);
      await pumpEventQueue();
      expect(repo.rowReads, hasLength(2), reason: 'null a intervalo lee ya');
      expect(scheduler.scheduled, isNotEmpty);
    });

    test(
      'cancel: si el removed del canal llega antes que la respuesta, la respuesta no borra la salida (M19 C9a, A1)',
      () async {
        repo.version = 3;
        final ProviderContainer container = build();
        container.read(downloadSyncStoreProvider);
        showRows(container);
        await pumpEventQueue();
        final DownloadListRow row = _row('j9', DownloadRowState.matching);
        repo.actionGate = Completer<void>();
        repo.cancelVersion = 6;

        final Future<bool> cancelling = container
            .read(serverDownloadsProvider.notifier)
            .cancel(row);
        container
            .read(downloadSyncStoreProvider.notifier)
            .applyChanged(
              version: 5,
              upserts: const <DownloadListRow>[],
              removed: <RemovedDownloadRow>[
                RemovedDownloadRow(
                  trackId: row.trackId,
                  variantKey: row.variantKey,
                  externalVideoId: null,
                  rowState: 'not_available',
                ),
              ],
              bulks: const <Map<String, Object?>>[],
              summary: null,
            );
        repo.actionGate!.complete();
        expect(await cancelling, isTrue);

        final DownloadSyncState store = container.read(
          downloadSyncStoreProvider,
        );
        expect(store.rowsFloor, 6, reason: 'la respuesta sí sube el suelo');
        expect(store.departed[row.key], 'not_available');
      },
    );

    test('tras un cancel correcto la version nueva llega al almacen', () async {
      repo.version = 3;
      final ProviderContainer container = build();
      container.read(downloadSyncStoreProvider);
      showRows(container);
      await pumpEventQueue();
      expect(container.read(downloadSyncStoreProvider).rowsFloor, 3);

      repo.version = 4;
      await container
          .read(serverDownloadsProvider.notifier)
          .cancel(_row('j9', DownloadRowState.downloading));
      expect(container.read(downloadSyncStoreProvider).rowsFloor, 4);
    });

    test(
      'la foto REST con version mayor conserva los lotes del canal',
      () async {
        repo.version = 3;
        final ProviderContainer container = build();
        container.read(downloadSyncStoreProvider);
        showRows(container);
        await pumpEventQueue();
        container
            .read(downloadSyncStoreProvider.notifier)
            .applyChanged(
              version: 4,
              upserts: const <DownloadListRow>[],
              removed: const <RemovedDownloadRow>[],
              bulks: <Map<String, Object?>>[
                <String, Object?>{'id': 'b1'},
                <String, Object?>{'id': 'b2'},
              ],
              summary: null,
            );

        repo.version = 5;
        await container.read(serverDownloadsProvider.notifier).refresh();

        final DownloadSyncState store = container.read(
          downloadSyncStoreProvider,
        );
        expect(store.rowsFloor, 5, reason: 'la foto REST entro');
        expect(store.bulks.map((Map<String, Object?> b) => b['id']), <Object?>[
          'b1',
          'b2',
        ]);
      },
    );

    test('el resumen de la raiz de la respuesta gana al derivado', () async {
      repo.version = 3;
      repo.rows = <DownloadListRow>[_row('j1', DownloadRowState.downloading)];
      repo.rootSummary = const DownloadRowsSummary(downloading: 4, failed: 2);
      final ProviderContainer container = build();
      container.read(downloadSyncStoreProvider);
      showRows(container);
      await pumpEventQueue();

      final DownloadRowsSummary summary = container
          .read(downloadSyncStoreProvider)
          .summary;
      expect(summary.downloading, 4);
      expect(summary.failed, 2);
    });

    test('sin resumen en la raiz se deriva de las filas', () async {
      repo.version = 3;
      repo.rows = <DownloadListRow>[_row('j1', DownloadRowState.downloading)];
      final ProviderContainer container = build();
      container.read(downloadSyncStoreProvider);
      showRows(container);
      await pumpEventQueue();

      final DownloadRowsSummary summary = container
          .read(downloadSyncStoreProvider)
          .summary;
      expect(summary.downloading, 1);
      expect(summary.failed, 0);
    });
  });
  group('M19 C4e: una lectura descartada se relee', () {
    test(
      'la primera lectura descartada no marca isLoaded y se relee a 1 s, una vez',
      () async {
        repo.version = 9;
        final ProviderContainer container = build();
        container
            .read(downloadSyncStoreProvider.notifier)
            .applySnapshot(
              version: 10,
              rows: <DownloadListRow>[_row('j1', DownloadRowState.downloading)],
              summary: const DownloadRowsSummary(downloading: 1),
            );
        final ProviderSubscription<ServerDownloadsState> rows = showRows(
          container,
        );
        await pumpEventQueue();

        expect(rows.read().isLoaded, isFalse, reason: 'no es su estado');
        expect(repo.rowReads, hasLength(1));
        expect(scheduler.scheduled.last.delay, kDiscardedReadRetryDelay);
        expect(container.read(downloadSyncStoreProvider).rows, hasLength(1));

        repo.version = 11;
        scheduler.fireLast();
        await pumpEventQueue();
        expect(repo.rowReads, hasLength(2), reason: 'hubo una relectura');
        expect(rows.read().isLoaded, isTrue);
      },
    );

    test('si la relectura tambien se descarta vuelve a la cadencia', () async {
      repo.version = 9;
      final ProviderContainer container = build();
      container
          .read(downloadSyncStoreProvider.notifier)
          .applySnapshot(
            version: 10,
            rows: const <DownloadListRow>[],
            summary: const DownloadRowsSummary(),
          );
      showRows(container);
      await pumpEventQueue();
      scheduler.fireLast();
      await pumpEventQueue();

      expect(repo.rowReads, hasLength(2));
      expect(
        scheduler.scheduled.last.delay,
        isNot(kDiscardedReadRetryDelay),
        reason: 'no encadena relecturas de 1 s',
      );
    });

    group('M19 C4h: la relectura respeta politica, errores y refresh', () {
      ProviderContainer discardingContainer({bool visible = true}) {
        repo.version = 9;
        final ProviderContainer container = build(visible: visible);
        container
            .read(downloadSyncStoreProvider.notifier)
            .applySnapshot(
              version: 10,
              rows: const <DownloadListRow>[],
              summary: const DownloadRowsSummary(),
            );
        return container;
      }

      test(
        'sin intervalo una lectura descartada no programa relectura',
        () async {
          final ProviderContainer container = discardingContainer(
            visible: false,
          );
          showRows(container);
          await pumpEventQueue();

          expect(repo.rowReads, hasLength(1));
          expect(scheduler.scheduled, isEmpty);
        },
      );

      test(
        'un error reinicia el aviso: la siguiente descartada se relee',
        () async {
          final ProviderContainer container = discardingContainer();
          showRows(container);
          await pumpEventQueue();
          repo.forced = const DownloadListFailure(DownloadsErrorCode.network);
          scheduler.fireLast();
          await pumpEventQueue();

          repo.forced = null;
          scheduler.fireLast();
          await pumpEventQueue();

          expect(scheduler.scheduled.last.delay, kDiscardedReadRetryDelay);
        },
      );

      test('refresh() reinicia el aviso: la descartada se relee', () async {
        final ProviderContainer container = discardingContainer();
        showRows(container);
        await pumpEventQueue();
        expect(scheduler.scheduled.last.delay, kDiscardedReadRetryDelay);

        await container.read(serverDownloadsProvider.notifier).refresh();
        await pumpEventQueue();

        expect(repo.rowReads, hasLength(2));
        expect(scheduler.scheduled.last.delay, kDiscardedReadRetryDelay);
      });
    });
  });

  group('M19 C4c: la insignia lee del almacen', () {
    test(
      'una lectura de summary alimenta el almacen sin tocar filas',
      () async {
        repo.version = 3;
        repo.rows = <DownloadListRow>[_row('j1', DownloadRowState.downloading)];
        final ProviderContainer container = build();
        container.read(downloadSyncStoreProvider);
        showRows(container);
        await pumpEventQueue();
        expect(container.read(downloadSyncStoreProvider).rowsFloor, 3);

        repo.summaryVersion = 4;
        repo.summary = const DownloadRowsSummary(downloading: 5, queued: 2);
        showBadge(container);
        await pumpEventQueue();

        final DownloadSyncState store = container.read(
          downloadSyncStoreProvider,
        );
        expect(store.summaryFloor, 4);
        expect(store.summary.downloading, 5);
        expect(store.rows, hasLength(1), reason: 'las filas no se tocan');
      },
    );

    test('un resumen con version vieja no pisa el del almacen', () async {
      final ProviderContainer container = build();
      container
          .read(downloadSyncStoreProvider.notifier)
          .applySnapshot(
            version: 10,
            rows: const <DownloadListRow>[],
            summary: const DownloadRowsSummary(downloading: 1),
          );
      repo.summaryVersion = 9;
      repo.summary = const DownloadRowsSummary(downloading: 8);
      final ProviderSubscription<int> badge = showBadge(container);
      await pumpEventQueue();

      expect(repo.summaryReads, isNotEmpty);
      expect(container.read(downloadSyncStoreProvider).summary.downloading, 1);
      expect(badge.read(), 1);
    });

    test('la cifra sale del almacen: un cambio del canal la mueve', () async {
      repo.summaryVersion = 5;
      repo.summary = const DownloadRowsSummary(downloading: 2);
      final ProviderContainer container = build();
      final ProviderSubscription<int> badge = showBadge(container);
      await pumpEventQueue();
      expect(badge.read(), 2);

      container
          .read(downloadSyncStoreProvider.notifier)
          .applyChanged(
            version: 6,
            upserts: const <DownloadListRow>[],
            removed: const <RemovedDownloadRow>[],
            bulks: const <Map<String, Object?>>[],
            summary: const DownloadRowsSummary(downloading: 7, queued: 1),
          );
      expect(badge.read(), 8, reason: 'el controlador sigue diciendo 2');
    });

    test('canal abierto: el resumen sondea a 30 s', () async {
      final ProviderContainer container = build();
      (container.read(realtimeChannelControllerProvider.notifier)
              as _FakeChannel)
          .set(const RealtimeOpen());
      showBadge(container);
      await pumpEventQueue();
      expect(scheduler.scheduled.last.delay, kFallbackIntervalChannelOpen);
    });

    test('sin insignia ni pantalla visibles el resumen no sondea', () async {
      final ProviderContainer container = build(visible: false);
      showBadge(container);
      await pumpEventQueue();
      expect(scheduler.scheduled, isEmpty);

      container.read(downloadsBadgeShownProvider.notifier).markShown();
      await pumpEventQueue();
      expect(scheduler.scheduled, isNotEmpty, reason: 'la insignia cuenta');
      expect(repo.summaryReads, hasLength(2));
    });
  });

  group('M19 C4i1: las respuestas de accion suben el suelo de filas', () {
    for (final bool isCancel in <bool>[true, false]) {
      test('M19 C4j: salir de la pantalla antes de la respuesta de '
          '${isCancel ? 'cancelar' : 'reintentar'} no impide subir el suelo',
          () async {
        final ProviderContainer container = build();
        container.read(downloadSyncStoreProvider);
        final ProviderSubscription<ServerDownloadsState> screen = showRows(
          container,
        );
        await pumpEventQueue();
        repo.actionGate = Completer<void>();
        repo.cancelVersion = 11;
        repo.retryVersion = 11;
        final ServerDownloadsController controller = container.read(
          serverDownloadsProvider.notifier,
        );
        final Future<bool> action = isCancel
            ? controller.cancel(_row('j9', DownloadRowState.matching))
            : controller.retry(_row('j9', DownloadRowState.failed));
        await pumpEventQueue();

        screen.close();
        await pumpEventQueue();
        repo.actionGate!.complete();

        expect(await action, isFalse, reason: 'ya no hay pantalla que refrescar');
        expect(container.read(downloadSyncStoreProvider).rowsFloor, 11);
      });
    }

    test(
      'criterio M14: una lectura anterior al cancel no resucita la fila',
      () async {
        final ProviderContainer container = build();
        final DownloadSyncStore store = container.read(
          downloadSyncStoreProvider.notifier,
        );
        store.applySnapshot(
          version: 10,
          rows: <DownloadListRow>[_row('j9', DownloadRowState.matching)],
          summary: const DownloadRowsSummary(matching: 1),
        );
        repo.held = <Completer<DownloadListResult>>[];
        showRows(container);
        await pumpEventQueue();
        expect(
          repo.held,
          hasLength(1),
          reason: 'la lectura vieja sale y espera',
        );

        repo.cancelVersion = 11;
        final Future<bool> cancelling = container
            .read(serverDownloadsProvider.notifier)
            .cancel(_row('j9', DownloadRowState.matching));
        await pumpEventQueue();
        expect(container.read(downloadSyncStoreProvider).rowsFloor, 11);
        expect(repo.held, hasLength(2), reason: 'la relectura del cancel');

        // Llega la lectura anterior: v10, con la fila todavia en matching.
        repo.held![0].complete(
          DownloadListSuccess(
            DownloadListResponse(
              items: const <DownloadInfoResponse>[],
              rows: <DownloadListRow>[
                _row('j9', DownloadRowState.matching, trackId: 'viejo'),
              ],
              version: 10,
            ),
          ),
        );
        await pumpEventQueue();
        expect(
          container
              .read(downloadSyncStoreProvider)
              .rows
              .values
              .map((DownloadListRow r) => r.trackId),
          <String?>['t1'],
          reason: 'la lectura v10 se descarta, no repinta',
        );

        // La relectura posterior: v11 sin la fila.
        repo.held![1].complete(
          const DownloadListSuccess(
            DownloadListResponse(
              items: <DownloadInfoResponse>[],
              rows: <DownloadListRow>[],
              version: 11,
            ),
          ),
        );
        expect(await cancelling, isTrue);
        await pumpEventQueue();
        expect(container.read(downloadSyncStoreProvider).rows, isEmpty);
        expect(container.read(downloadSyncStoreProvider).rowsFloor, 11);
      },
    );

    test(
      'la respuesta de reintentar sube el suelo antes de la relectura',
      () async {
        repo.version = 3;
        final ProviderContainer container = build();
        container.read(downloadSyncStoreProvider);
        showRows(container);
        await pumpEventQueue();

        repo.retryVersion = 8;
        repo.held = <Completer<DownloadListResult>>[];
        final Future<bool> retrying = container
            .read(serverDownloadsProvider.notifier)
            .retry(_row('j1', DownloadRowState.failed));
        await pumpEventQueue();
        expect(container.read(downloadSyncStoreProvider).rowsFloor, 8);
        repo.held![0].complete(
          const DownloadListSuccess(
            DownloadListResponse(
              items: <DownloadInfoResponse>[],
              rows: <DownloadListRow>[],
              version: 8,
            ),
          ),
        );
        expect(await retrying, isTrue);
      },
    );

    test(
      'sin version en la respuesta (servidor viejo) todo sigue igual',
      () async {
        repo.version = 3;
        final ProviderContainer container = build();
        container.read(downloadSyncStoreProvider);
        showRows(container);
        await pumpEventQueue();

        repo.version = 4;
        expect(
          await container
              .read(serverDownloadsProvider.notifier)
              .cancel(_row('j9', DownloadRowState.downloading)),
          isTrue,
        );
        expect(container.read(downloadSyncStoreProvider).rowsFloor, 4);
      },
    );
  });
}

class _FakeChannel extends RealtimeChannelController {
  @override
  RealtimeConnectionState build() => const RealtimeStopped();

  void set(RealtimeConnectionState next) => state = next;
}
