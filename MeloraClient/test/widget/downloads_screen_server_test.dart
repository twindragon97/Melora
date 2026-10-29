// Pantalla Downloads sobre el controlador real del servidor (M14 C3a), en los
// dos shells: grupos y contadores, Cancel solo con job, Try again, la hoja de
// elección con `resolution_id`, el vacío y la fila externa que solo tiene
// `display_snapshot`.

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/downloads_repository.dart';
import 'package:melora_client/data/api/downloads_responses.dart';
import 'package:melora_client/data/api/matching_repository.dart';
import 'package:melora_client/data/api/matching_responses.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/features/downloads/desktop_downloads_screen.dart';
import 'package:melora_client/features/downloads/downloads_screen.dart';
import 'package:melora_client/state/download_sync_store.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/state/server_downloads_controller.dart';
import 'package:melora_client/state/import_sync.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/download_progress_bar.dart';
import 'package:melora_client/ui/error_state.dart';
import 'package:melora_client/ui/loading_state.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_signed_in_session.dart';
import '../support/inert_import_sync.dart';
import '../support/playlist_download_fakes.dart' show ManualPollScheduler;
import '../support/realtime_fakes.dart' show StoppedRealtimeChannel;

// Las filas del almacén se indexan por clave: una fila sin pista necesita un
// id externo propio, como las del servidor, o todas colapsarían en una.
int _rowCounter = 0;

DownloadListRow _row(
  DownloadRowState rowState, {
  String? jobId,
  String? trackId,
  String? variantKey,
  String? resolutionId,
  double? percent,
  double? speedBps,
  String? state,
  String? failureClass,
  DownloadDisplaySnapshot? snapshot,
  int? queuePosition,
  DownloadQueueWait? queueWait,
}) => DownloadListRow(
  jobId: jobId,
  trackId: trackId,
  variantKey: variantKey,
  state: state ?? rowState.name,
  rowState: rowState,
  phase: null,
  bytesDone: null,
  bytesTotal: null,
  percent: percent,
  speedBps: speedBps,
  etaS: null,
  failureReason: null,
  failureClass: failureClass,
  resolutionId: resolutionId,
  externalVideoId: trackId == null ? 'ext-${_rowCounter++}' : null,
  displaySnapshot: snapshot,
  queuePosition: queuePosition,
  queueWait: queueWait,
);

DownloadDisplaySnapshot _snap(String title, {String artist = 'Some Artist'}) =>
    DownloadDisplaySnapshot(
      title: title,
      artists: <String>[artist],
      durationMs: 215000,
      thumbnail: null,
    );

class _FakeDownloads
    implements
        DownloadRowsRepository,
        DownloadsRepository,
        DownloadRetryRepository {
  List<DownloadListRow> rows = <DownloadListRow>[];
  int? version;
  int rowReads = 0;

  /// La lectura de filas falla.
  bool failRowRead = false;

  /// Si no es `null`, la lectura de filas espera a que se complete.
  Completer<void>? readGate;
  final List<String> cancelled = <String>[];
  final List<Map<String, String>> retried = <Map<String, String>>[];

  /// Si no es `null`, cancelar y reintentar esperan a que se complete.
  Completer<void>? gate;

  /// El servidor rechaza cancelar y reintentar.
  bool failRequests = false;

  @override
  Future<DownloadListResult> listDownloadRows({required String baseUrl}) async {
    rowReads++;
    await readGate?.future;
    if (failRowRead) {
      return const DownloadListFailure(DownloadsErrorCode.forbidden);
    }
    return DownloadListSuccess(
      DownloadListResponse(
        items: const <DownloadInfoResponse>[],
        rows: rows,
        version: version,
      ),
    );
  }

  @override
  Future<DownloadSummaryResult> listDownloadSummary({
    required String baseUrl,
  }) async => const DownloadSummarySuccess(DownloadRowsSummary());

  @override
  Future<DownloadListResult> listDownloads({required String baseUrl}) =>
      throw StateError('la pantalla usa la vista rows');

  @override
  Future<CancelDownloadResult> cancelDownload({
    required String baseUrl,
    required String jobId,
  }) async {
    expect(baseUrl, 'http://melora.test');
    cancelled.add(jobId);
    await gate?.future;
    if (failRequests) {
      return const CancelDownloadFailure(DownloadsErrorCode.forbidden);
    }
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
    await gate?.future;
    if (failRequests) {
      return const RequestDownloadFailure(DownloadsErrorCode.forbidden);
    }
    return const RequestDownloadSuccess(
      RequestDownloadResponse(result: DownloadResult.created),
    );
  }
}

class _FakeMatching implements MatchingRepository {
  final List<String> dossiersRead = <String>[];
  bool acceptChoices = false;

  @override
  Future<ResolutionRequestResult> requestResolution({
    required String baseUrl,
    required String trackId,
  }) => throw StateError('la fila ya trae resolution_id: no se pide otra');

  @override
  Future<ResolutionReadResult> readResolution({
    required String baseUrl,
    required String resolutionId,
  }) async {
    expect(baseUrl, 'http://melora.test');
    dossiersRead.add(resolutionId);
    return ResolutionReadSuccess(
      ResolutionResponse(
        id: resolutionId,
        trackId: 't9',
        state: 'needs_choice',
        targetTitle: 'Song N',
        candidates: const <MatchCandidateResponse>[
          MatchCandidateResponse(
            videoId: 'aaaaaaaaaaa',
            title: 'Song N (live)',
            artists: <String>['Some Artist'],
            albumTitle: null,
            durationSeconds: 200,
            isOfficialAudio: false,
            band: MatchBand.medium,
            degradations: <String>[],
            discardReason: null,
          ),
        ],
        discarded: const <MatchCandidateResponse>[],
      ),
    );
  }

  @override
  Future<ChoiceResult> choose({
    required String baseUrl,
    required String resolutionId,
    required String? videoId,
  }) async {
    if (!acceptChoices) {
      throw StateError('esta prueba no elige');
    }
    return const ChoiceSuccess(
      ChoiceResponse(state: 'resolved_manual', identityConfirmed: true),
    );
  }
}

void main() {
  late _FakeDownloads downloads;
  late _FakeMatching matching;

  setUp(() {
    downloads = _FakeDownloads();
    matching = _FakeMatching();
    FakeSignedInSession.userId = 'user-a';
  });

  Future<void> pumpScreen(
    WidgetTester tester,
    MeloraShell shell, {
    ManualPollScheduler? scheduler,
  }) async {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = shell == MeloraShell.desktop
        ? const Size(1500, 3000)
        : const Size(800, 3000);
    addTearDown(tester.view.reset);
    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          sessionControllerProvider.overrideWith(FakeSignedInSession.new),
          importSyncProvider.overrideWith(InertImportSync.new),
          downloadRowsRepositoryProvider.overrideWithValue(downloads),
          downloadsRepositoryProvider.overrideWithValue(downloads),
          downloadRetryRepositoryProvider.overrideWithValue(downloads),
          matchingRepositoryProvider.overrideWithValue(matching),
          serverDownloadsPollSchedulerProvider.overrideWithValue(
            (scheduler ?? ManualPollScheduler()).call,
          ),
          platformOverrideProvider.overrideWithValue(shell),
          toastSchedulerProvider.overrideWithValue((_, _) {}),
          realtimeChannelControllerProvider.overrideWith(
            StoppedRealtimeChannel.new,
          ),
        ],
        child: MaterialApp(
          theme: shell == MeloraShell.desktop
              ? MeloraTheme.desktop()
              : MeloraTheme.mobile(),
          home: Scaffold(
            body: shell == MeloraShell.desktop
                ? const DesktopDownloadsScreen()
                : const DownloadsScreen(),
          ),
        ),
      ),
    );
    // Primera lectura: el sondeo arranca en un microtask.
    await tester.pump();
    await tester.pump();
  }

  group('Escritorio: tarjeta Speed y barras (M16 C2)', () {
    testWidgets('la tarjeta suma la velocidad de mis filas descargando', (
      tester,
    ) async {
      downloads.rows = <DownloadListRow>[
        _row(
          DownloadRowState.downloading,
          jobId: 'd1',
          percent: 10,
          speedBps: 3200000,
          snapshot: _snap('Song A'),
        ),
        _row(
          DownloadRowState.downloading,
          jobId: 'd2',
          percent: 20,
          speedBps: 3300000,
          snapshot: _snap('Song B'),
        ),
      ];
      await pumpScreen(tester, MeloraShell.desktop);

      expect(
        find.text(AppStrings.downloadsSpeedLabel.toUpperCase()),
        findsOneWidget,
      );
      expect(find.text('6.5 MB/s'), findsOneWidget);
    });

    testWidgets('sin filas descargando, con pausa propia o sin velocidad '
        'enseña guion', (tester) async {
      downloads.rows = <DownloadListRow>[
        _row(
          DownloadRowState.queued,
          jobId: 'q1',
          speedBps: 5000000,
          queueWait: DownloadQueueWait.pausedByYou,
          snapshot: _snap('Song Q'),
        ),
        _row(
          DownloadRowState.downloading,
          jobId: 'd1',
          percent: 10,
          snapshot: _snap('Song A'),
        ),
      ];
      await pumpScreen(tester, MeloraShell.desktop);

      expect(find.text(AppStrings.downloadsSpeedNone), findsOneWidget);
      expect(find.textContaining('MB/s'), findsNothing);
    });

    testWidgets('Speed va antes que Failed', (tester) async {
      downloads.rows = <DownloadListRow>[];
      await pumpScreen(tester, MeloraShell.desktop);

      final double speedX = tester
          .getTopLeft(find.text(AppStrings.downloadsSpeedLabel.toUpperCase()))
          .dx;
      final double failedX = tester
          .getTopLeft(
            find.text(
              AppStrings.availabilityLabel(
                Availability.failed,
                MeloraShell.desktop,
              ).toUpperCase(),
            ),
          )
          .dx;
      expect(speedX, lessThan(failedX));
    });

    testWidgets('la barra solo sale en las filas que descargan', (
      tester,
    ) async {
      downloads.rows = <DownloadListRow>[
        _row(
          DownloadRowState.downloading,
          jobId: 'd1',
          percent: 10,
          speedBps: 1000000,
          snapshot: _snap('Song A'),
        ),
        _row(DownloadRowState.queued, jobId: 'q1', snapshot: _snap('Song Q')),
        _row(
          DownloadRowState.failed,
          jobId: 'f1',
          trackId: 'tf',
          variantKey: 'vf',
          snapshot: _snap('Song F'),
        ),
      ];
      await pumpScreen(tester, MeloraShell.desktop);

      expect(find.byType(DownloadProgressBar), findsOneWidget);
    });
  });

  for (final MeloraShell shell in MeloraShell.values) {
    group('Downloads en ${shell.name}', () {
      // En escritorio las cifras de arriba repiten los contadores de grupo.
      final int statCopies = shell == MeloraShell.desktop ? 2 : 1;

      String? toastMessage(WidgetTester tester) => ProviderScope.containerOf(
        tester.element(find.byType(Scaffold).first),
      ).read(toastControllerProvider).message;

      testWidgets('Try again que falla avisa, y mientras vuela no se manda '
          'dos veces', (tester) async {
        downloads.rows = <DownloadListRow>[
          _row(
            DownloadRowState.failed,
            jobId: 'f1',
            trackId: 'tf',
            variantKey: 'vf',
            snapshot: _snap('Song F'),
          ),
        ];
        downloads.failRequests = true;
        downloads.gate = Completer<void>();
        await pumpScreen(tester, shell);

        await tester.tap(find.text(AppStrings.actionRetryDownload));
        await tester.pump();
        await tester.tap(
          find.text(AppStrings.actionRetryDownload),
          warnIfMissed: false,
        );
        await tester.pump();
        downloads.gate!.complete();
        await tester.pump();
        await tester.pump();

        expect(downloads.retried, hasLength(1));
        expect(toastMessage(tester), AppStrings.downloadRequestFailed);
      });

      testWidgets('Cancel que falla avisa, y mientras vuela no se manda dos '
          'veces', (tester) async {
        downloads.rows = <DownloadListRow>[
          _row(
            DownloadRowState.downloading,
            jobId: 'd1',
            percent: 40,
            snapshot: _snap('Song D1'),
          ),
        ];
        downloads.failRequests = true;
        downloads.gate = Completer<void>();
        await pumpScreen(tester, shell);

        final Finder cancel = find.byTooltip(AppStrings.downloadsCancelRequest);
        await tester.tap(cancel);
        await tester.pump();
        await tester.tap(cancel, warnIfMissed: false);
        await tester.pump();
        downloads.gate!.complete();
        await tester.pump();
        await tester.pump();

        expect(downloads.cancelled, <String>['d1']);
        expect(toastMessage(tester), AppStrings.downloadRequestFailed);
      });

      testWidgets('needs_pick sin resolution_id no pinta la píldora Choose', (
        tester,
      ) async {
        downloads.rows = <DownloadListRow>[
          _row(
            DownloadRowState.needsPick,
            trackId: 't9',
            variantKey: 'v9',
            snapshot: _snap('Song N'),
          ),
        ];
        await pumpScreen(tester, shell);

        expect(find.text('Song N'), findsOneWidget);
        expect(find.text(AppStrings.rowActionChoose), findsNothing);
      });

      testWidgets('doble toque en Choose abre una sola hoja', (tester) async {
        downloads.rows = <DownloadListRow>[
          _row(
            DownloadRowState.needsPick,
            trackId: 't9',
            variantKey: 'v9',
            resolutionId: 'res-1',
            snapshot: _snap('Song N'),
          ),
        ];
        await pumpScreen(tester, shell);

        final Finder choose = find.text(AppStrings.rowActionChoose);
        await tester.tap(choose);
        await tester.tap(choose, warnIfMissed: false);
        await tester.pumpAndSettle();

        expect(matching.dossiersRead, <String>['res-1']);
      });

      testWidgets('M20 CF5: elegir en una fila de importación (sin pista ni '
          'variante) avisa de éxito y no pide descarga', (tester) async {
        matching.acceptChoices = true;
        downloads.rows = <DownloadListRow>[
          _row(
            DownloadRowState.needsPick,
            resolutionId: 'res-1',
            snapshot: _snap('Song N'),
          ),
        ];
        await pumpScreen(tester, shell);

        await tester.tap(find.text(AppStrings.rowActionChoose));
        await tester.pumpAndSettle();
        await tester.tap(find.text('Song N (live)'));
        await tester.pumpAndSettle();

        // `requestDownload` de este fake lanza: pedir descarga rompería la
        // prueba además de cambiar el aviso.
        expect(toastMessage(tester), AppStrings.needsPickChosenByServer);
      });

      testWidgets('M19 C4h: dos lecturas REST descartadas con el almacen '
          'lleno enseñan las filas, no el esqueleto', (tester) async {
        downloads.version = 10;
        downloads.readGate = Completer<void>();
        final ManualPollScheduler scheduler = ManualPollScheduler();
        await pumpScreen(tester, shell, scheduler: scheduler);
        // El canal pone la foto v11 mientras la primera lectura REST vuela.
        ProviderScope.containerOf(tester.element(find.byType(Scaffold).first))
            .read(downloadSyncStoreProvider.notifier)
            .applySnapshot(
              version: 11,
              rows: <DownloadListRow>[
                _row(
                  DownloadRowState.downloading,
                  jobId: 'd1',
                  percent: 40,
                  snapshot: _snap('Song D1'),
                ),
              ],
              summary: const DownloadRowsSummary(downloading: 1),
            );
        downloads.readGate!.complete();
        await tester.pump();
        await tester.pump();
        scheduler.fireLast();
        await tester.pump();
        await tester.pump();

        expect(downloads.rowReads, 2, reason: 'las dos fueron descartadas');
        expect(find.text('Song D1'), findsOneWidget);
        expect(find.byType(LoadingState), findsNothing);
      });

      testWidgets('M19 C4j: un suelo puesto por una accion, sin filas, con la '
          'lectura en vuelo, enseña el esqueleto y no el vacio', (
        tester,
      ) async {
        downloads.readGate = Completer<void>();
        await pumpScreen(tester, shell);
        ProviderScope.containerOf(tester.element(find.byType(Scaffold).first))
            .read(downloadSyncStoreProvider.notifier)
            .applyActionResponse(version: 12, rows: true);
        await tester.pump();

        expect(find.byType(LoadingState), findsOneWidget);
        expect(find.text(AppStrings.downloadsEmpty), findsNothing);
        downloads.readGate!.complete();
        await tester.pump();
      });

      testWidgets('M19 C4j: un suelo puesto por una accion, sin filas, con la '
          'lectura fallida, enseña el error y no el vacio', (tester) async {
        downloads.failRowRead = true;
        await pumpScreen(tester, shell);
        ProviderScope.containerOf(tester.element(find.byType(Scaffold).first))
            .read(downloadSyncStoreProvider.notifier)
            .applyActionResponse(version: 12, rows: true);
        await tester.pump();

        expect(find.byType(ErrorState), findsOneWidget);
        expect(find.text(AppStrings.downloadsEmpty), findsNothing);
      });

      testWidgets('M19 C4h: una fila en validacion no enseña «100%»', (
        tester,
      ) async {
        downloads.rows = <DownloadListRow>[
          _row(
            DownloadRowState.downloading,
            jobId: 'd1',
            percent: 100,
            state: 'validating',
            snapshot: _snap('Song D1'),
          ),
        ];
        await pumpScreen(tester, shell);

        expect(find.text('Song D1'), findsOneWidget);
        expect(find.text('100%'), findsNothing);
      });

      testWidgets('una descarga sin percent no enseña «0%»', (tester) async {
        downloads.rows = <DownloadListRow>[
          _row(
            DownloadRowState.downloading,
            jobId: 'd1',
            snapshot: _snap('Song D1'),
          ),
        ];
        await pumpScreen(tester, shell);

        expect(find.text('Song D1'), findsOneWidget);
        expect(find.text('0%'), findsNothing);
      });

      testWidgets('D-225: descarga sin total pinta la barra indeterminada', (
        tester,
      ) async {
        downloads.rows = <DownloadListRow>[
          _row(
            DownloadRowState.downloading,
            jobId: 'd1',
            snapshot: _snap('Song D1'),
          ),
        ];
        await pumpScreen(tester, shell);

        final DownloadProgressBar bar = tester.widget(
          find.byType(DownloadProgressBar),
        );
        expect(bar.fraction, isNull);
      });

      testWidgets('D-225: descarga con percent pinta la barra determinada', (
        tester,
      ) async {
        downloads.rows = <DownloadListRow>[
          _row(
            DownloadRowState.downloading,
            jobId: 'd1',
            percent: 42,
            snapshot: _snap('Song D1'),
          ),
        ];
        await pumpScreen(tester, shell);

        final DownloadProgressBar bar = tester.widget(
          find.byType(DownloadProgressBar),
        );
        expect(bar.fraction, closeTo(0.42, 1e-9));
      });

      testWidgets('muestra cada grupo con su contador', (tester) async {
        downloads.rows = <DownloadListRow>[
          _row(
            DownloadRowState.downloading,
            jobId: 'd1',
            percent: 40,
            snapshot: _snap('Song D1'),
          ),
          _row(
            DownloadRowState.downloading,
            jobId: 'd2',
            percent: 10,
            snapshot: _snap('Song D2'),
          ),
          _row(
            DownloadRowState.queued,
            jobId: 'q1',
            snapshot: _snap('Song Q1'),
          ),
          _row(DownloadRowState.queued, snapshot: _snap('Song Q2')),
          _row(
            DownloadRowState.matching,
            jobId: 'm1',
            snapshot: _snap('Song M1'),
          ),
          _row(
            DownloadRowState.needsPick,
            trackId: 't9',
            variantKey: 'v9',
            resolutionId: 'res-1',
            snapshot: _snap('Song N'),
          ),
          _row(
            DownloadRowState.failed,
            jobId: 'f1',
            trackId: 'tf',
            variantKey: 'vf',
            snapshot: _snap('Song F'),
          ),
        ];
        await pumpScreen(tester, shell);

        for (final String label in <String>[
          'DOWNLOADING',
          'QUEUED',
          'NEEDS YOUR PICK',
          'FAILED',
        ]) {
          expect(
            find.text(label),
            findsNWidgets(label == 'NEEDS YOUR PICK' ? 1 : statCopies),
            reason: label,
          );
        }
        // Downloading: 2; Queued incluye matching: 3.
        expect(find.text('2'), findsNWidgets(statCopies));
        expect(find.text('3'), findsNWidgets(statCopies));
        for (final String title in <String>[
          'Song D1',
          'Song D2',
          'Song Q1',
          'Song Q2',
          'Song M1',
          'Song N',
          'Song F',
        ]) {
          expect(find.text(title), findsOneWidget, reason: title);
        }
        // Lo que el prototipo tenía y esta fase no soporta no se enseña.
        expect(find.text('Pause all'), findsNothing);
        expect(find.text('Clear finished'), findsNothing);
        expect(find.textContaining('Drag to reprioritise'), findsNothing);
        expect(find.textContaining('free space'), findsNothing);
      });

      testWidgets('Cancel solo en filas con job y llama a cancel', (
        tester,
      ) async {
        downloads.rows = <DownloadListRow>[
          _row(
            DownloadRowState.downloading,
            jobId: 'd1',
            percent: 40,
            snapshot: _snap('Song D1'),
          ),
          _row(DownloadRowState.queued, snapshot: _snap('Song sin job')),
        ];
        await pumpScreen(tester, shell);

        final Finder cancel = find.byTooltip(AppStrings.downloadsCancelRequest);
        expect(cancel, findsOneWidget);
        await tester.tap(cancel);
        await tester.pump();
        await tester.pump();

        expect(downloads.cancelled, <String>['d1']);
      });

      testWidgets('Try again reintenta la fila fallida', (tester) async {
        downloads.rows = <DownloadListRow>[
          _row(
            DownloadRowState.failed,
            jobId: 'f1',
            trackId: 'tf',
            variantKey: 'vf',
            snapshot: _snap('Song F'),
          ),
        ];
        await pumpScreen(tester, shell);

        await tester.tap(find.text(AppStrings.actionRetryDownload));
        await tester.pump();
        await tester.pump();

        expect(downloads.retried, <Map<String, String>>[
          <String, String>{'track': 'tf', 'variant': 'vf'},
        ]);
      });

      testWidgets('una fila needs_pick abre la hoja con su resolution_id', (
        tester,
      ) async {
        downloads.rows = <DownloadListRow>[
          _row(
            DownloadRowState.needsPick,
            trackId: 't9',
            variantKey: 'v9',
            resolutionId: 'res-1',
            snapshot: _snap('Song N'),
          ),
        ];
        await pumpScreen(tester, shell);

        await tester.tap(find.text(AppStrings.rowActionChoose));
        await tester.pumpAndSettle();

        expect(matching.dossiersRead, <String>['res-1']);
        expect(find.text('Song N (live)'), findsOneWidget);
      });

      testWidgets('M20 C6 [DM-9]: un pick de importación sin pista se pinta y '
          'al tocarlo abre la hoja por su resolution_id', (tester) async {
        // Como lo manda el servidor para una importación: ni `track_id` ni
        // `external_video_id`, solo `resolution_id` y `display_snapshot`.
        final List<DownloadListRow> parsed = <DownloadListRow>[
          for (final (String id, String title) in <(String, String)>[
            ('res-A', 'Song Import A'),
            ('res-B', 'Song Import B'),
          ])
            DownloadListRow.fromJson(<String, dynamic>{
              'job_id': null,
              'track_id': null,
              'variant_key': null,
              'state': 'needs_pick',
              'row_state': 'needs_pick',
              'resolution_id': id,
              'external_video_id': null,
              'display_snapshot': <String, dynamic>{
                'title': title,
                'artists': <String>['Import Artist'],
              },
            }),
        ];
        downloads.rows = parsed;
        await pumpScreen(tester, shell);

        expect(find.text('Song Import A'), findsOneWidget);
        expect(find.text('Song Import B'), findsOneWidget);
        expect(find.textContaining('Import Artist'), findsNWidgets(2));

        await tester.tap(find.text('Song Import B'));
        await tester.pumpAndSettle();
        if (shell == MeloraShell.desktop) {
          // En escritorio el destino es la píldora «Choose», no la fila.
          expect(matching.dossiersRead, isEmpty);
          await tester.tap(find.text(AppStrings.rowActionChoose).last);
          await tester.pumpAndSettle();
        }

        expect(matching.dossiersRead, <String>['res-B']);
        expect(find.text('Song N (live)'), findsOneWidget);
      });

      testWidgets('sin filas enseña el vacío y la nota del servidor', (
        tester,
      ) async {
        await pumpScreen(tester, shell);

        expect(find.text(AppStrings.downloadsEmpty), findsOneWidget);
        expect(find.text(AppStrings.downloadsFindMusic), findsOneWidget);
        expect(find.text(AppStrings.downloadsServerNote), findsOneWidget);
        expect(find.byTooltip(AppStrings.downloadsCancelRequest), findsNothing);
      });

      testWidgets('una fila externa solo con display_snapshot se pinta', (
        tester,
      ) async {
        downloads.rows = <DownloadListRow>[
          _row(
            DownloadRowState.queued,
            snapshot: _snap('Externa', artist: 'Artista X'),
          ),
          _row(DownloadRowState.queued),
        ];
        await pumpScreen(tester, shell);

        expect(find.text('Externa'), findsOneWidget);
        expect(find.textContaining('Artista X'), findsOneWidget);
        expect(find.textContaining('3:35'), findsOneWidget);
        // Sin snapshot, un título neutro y no una cadena vacía.
        expect(find.text(AppStrings.downloadsUnknownTrack), findsOneWidget);
      });

      testWidgets('D-233: «Paused by you» no pinta barra, porcentaje ni #n '
          'aunque la fila traiga progreso', (tester) async {
        downloads.rows = <DownloadListRow>[
          _row(
            DownloadRowState.downloading,
            jobId: 'jp',
            trackId: 'tp',
            variantKey: 'vp',
            percent: 40,
            queuePosition: 2,
            queueWait: DownloadQueueWait.pausedByYou,
            snapshot: _snap('Pausada'),
          ),
        ];
        await pumpScreen(tester, shell);

        expect(find.text('Pausada'), findsOneWidget);
        expect(find.text('Paused by you'), findsOneWidget);
        expect(find.byType(DownloadProgressBar), findsNothing);
        expect(find.textContaining('%'), findsNothing);
        expect(find.textContaining('#'), findsNothing);
      });

      testWidgets('#n sale de queue_position del servidor, y sin el no hay #', (
        tester,
      ) async {
        downloads.rows = <DownloadListRow>[
          _row(
            DownloadRowState.queued,
            jobId: 'j3',
            trackId: 't3',
            variantKey: 'v3',
            queuePosition: 3,
            snapshot: _snap('Tercera'),
          ),
          _row(
            DownloadRowState.queued,
            jobId: 'jn',
            trackId: 'tn',
            variantKey: 'vn',
            snapshot: _snap('Sin posicion'),
          ),
        ];
        await pumpScreen(tester, shell);

        expect(find.text('#3'), findsOneWidget);
        expect(find.textContaining('#'), findsOneWidget);
      });

      testWidgets('cada queue_wait enseña su texto', (tester) async {
        downloads.rows = <DownloadListRow>[
          for (final DownloadQueueWait wait in DownloadQueueWait.values)
            _row(
              DownloadRowState.queued,
              jobId: 'j-${wait.name}',
              trackId: 't-${wait.name}',
              variantKey: 'v-${wait.name}',
              queueWait: wait,
              snapshot: _snap('Pista ${wait.name}'),
            ),
        ];
        await pumpScreen(tester, shell);

        for (final DownloadQueueWait wait in DownloadQueueWait.values) {
          expect(
            find.text(AppStrings.downloadQueueWaitLabel(wait)),
            findsOneWidget,
            reason: wait.name,
          );
        }
        expect(
          find.text(
            'Downloads are paused for a few minutes so YouTube doesn\x27t '
            'block this server',
          ),
          findsOneWidget,
        );
      });

      testWidgets('sin queue_wait la fila queda como hoy', (tester) async {
        downloads.rows = <DownloadListRow>[
          _row(
            DownloadRowState.queued,
            jobId: 'jq',
            trackId: 'tq',
            variantKey: 'vq',
            snapshot: _snap('Normal'),
          ),
        ];
        await pumpScreen(tester, shell);

        for (final DownloadQueueWait wait in DownloadQueueWait.values) {
          expect(
            find.text(AppStrings.downloadQueueWaitLabel(wait)),
            findsNothing,
          );
        }
        expect(find.textContaining('#'), findsNothing);
        expect(find.text('Normal'), findsOneWidget);
      });

      testWidgets('una fila puesta en el almacen aparece, y una removed '
          'desaparece, sin pasar por el controlador', (tester) async {
        await pumpScreen(tester, shell);
        expect(find.text('Del canal'), findsNothing);

        final DownloadSyncStore store = ProviderScope.containerOf(
          tester.element(find.byType(Scaffold).first),
        ).read(downloadSyncStoreProvider.notifier);
        final DownloadListRow channelRow = _row(
          DownloadRowState.queued,
          jobId: 'jc',
          trackId: 'tc',
          variantKey: 'vc',
          snapshot: _snap('Del canal'),
        );
        store.applyChanged(
          version: 10,
          upserts: <DownloadListRow>[channelRow],
          removed: const <RemovedDownloadRow>[],
          bulks: const <Map<String, Object?>>[],
          summary: null,
        );
        await tester.pump();
        expect(find.text('Del canal'), findsOneWidget);

        store.applyChanged(
          version: 11,
          upserts: const <DownloadListRow>[],
          removed: <RemovedDownloadRow>[
            const RemovedDownloadRow(
              trackId: 'tc',
              variantKey: 'vc',
              externalVideoId: null,
              rowState: 'available',
            ),
          ],
          bulks: const <Map<String, Object?>>[],
          summary: null,
        );
        await tester.pump();
        expect(find.text('Del canal'), findsNothing);
      });
    });
  }
}
