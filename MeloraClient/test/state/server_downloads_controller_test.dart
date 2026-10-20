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
import 'package:melora_client/state/server_downloads_controller.dart';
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

  /// Si no es null, cada lectura de filas espera a que la prueba la complete.
  List<Completer<DownloadListResult>>? held;
  DownloadRowsSummary summary = const DownloadRowsSummary();
  final List<String> rowReads = <String>[];
  final List<String> summaryReads = <String>[];
  final List<String> cancelled = <String>[];
  final List<Map<String, String>> retried = <Map<String, String>>[];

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
          ),
        );
  }

  @override
  Future<DownloadSummaryResult> listDownloadSummary({
    required String baseUrl,
  }) async {
    summaryReads.add(baseUrl);
    return DownloadSummarySuccess(summary);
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
    return const CancelDownloadSuccess(
      CancelDownloadResponse(result: 'cancelled'),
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
    return const RequestDownloadSuccess(
      RequestDownloadResponse(result: DownloadResult.created),
    );
  }
}

void main() {
  final TestWidgetsFlutterBinding binding =
      TestWidgetsFlutterBinding.ensureInitialized();

  late _FakeDownloads repo;
  late ManualPollScheduler scheduler;

  ProviderContainer build({MeloraShell shell = MeloraShell.desktop}) {
    FakeSignedInSession.userId = 'user-a';
    final ProviderContainer container = ProviderContainer(
      overrides: [
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        downloadsRepositoryProvider.overrideWithValue(repo),
        downloadRowsRepositoryProvider.overrideWithValue(repo),
        downloadRetryRepositoryProvider.overrideWithValue(repo),
        serverDownloadsPollSchedulerProvider.overrideWithValue(scheduler.call),
        platformOverrideProvider.overrideWithValue(shell),
      ],
    );
    addTearDown(container.dispose);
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
      expect(scheduler.scheduled.last.delay, kDownloadsActivePollInterval);

      repo.rows = <DownloadListRow>[];
      scheduler.fireLast();
      await pumpEventQueue();
      expect(repo.rowReads, hasLength(2));
      expect(scheduler.scheduled.last.delay, kDownloadsIdlePollInterval);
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

  test(
    'refresh con una lectura en vuelo: la lectura vieja que termina despues '
    'no pisa la nueva (R1d-L1)',
    () async {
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
            DownloadListResponse(items: const <DownloadInfoResponse>[], rows: rows),
          );
      // B (la nueva) ve la fila cancelada ausente; A (la vieja) aun la trae.
      repo.held![1].complete(listing(<DownloadListRow>[]));
      await refreshed;
      repo.held![0].complete(
        listing(<DownloadListRow>[_row('j1', DownloadRowState.downloading)]),
      );
      await pumpEventQueue();

      expect(container.read(serverDownloadsProvider).rows, isEmpty);
    },
  );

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
}
