/// M19 C4k (R5-L1): salir de la pantalla de detalle con la respuesta de
/// descargar o de cancelar en vuelo no impide que el suelo de filas del
/// almacén suba. El servidor ya aplicó la acción; si el suelo no subiera, una
/// foto anterior la desharía.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/catalog_repository.dart';
import 'package:melora_client/data/api/catalog_result.dart';
import 'package:melora_client/data/api/downloads_repository.dart';
import 'package:melora_client/data/api/downloads_responses.dart';
import 'package:melora_client/data/api/matching_repository.dart';
import 'package:melora_client/data/api/matching_responses.dart';
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/features/detail/detail_scaffold.dart';
import 'package:melora_client/state/download_sync_store.dart';
import 'package:melora_client/state/external_download_controller.dart';
import 'package:melora_client/state/server_catalog_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';

import '../support/fake_catalog_repository.dart';
import '../support/fake_signed_in_session.dart';
import '../support/quiet_downloads_sync.dart';

const int _actionVersion = 21;

class _ResolvedAutoMatching implements MatchingRepository {
  @override
  Future<ResolutionRequestResult> requestResolution({
    required String baseUrl,
    required String trackId,
  }) async => const ResolutionRequestSuccess(
    ResolutionRequestResponse(
      id: null,
      state: 'resolved_auto',
      needsYourPick: false,
    ),
  );

  @override
  Future<ResolutionReadResult> readResolution({
    required String baseUrl,
    required String resolutionId,
  }) async => const ResolutionReadFailure(MatchingErrorCode.invalidResponse);

  @override
  Future<ChoiceResult> choose({
    required String baseUrl,
    required String resolutionId,
    required String? videoId,
  }) async => const ChoiceFailure(MatchingErrorCode.invalidResponse);
}

/// Retiene la respuesta de descargar y la de cancelar hasta que la prueba
/// suelta la compuerta; ambas traen `version` [_actionVersion].
class _GatedDownloads implements DownloadsRepository {
  final Completer<void> gate = Completer<void>();
  String? listedTrackId;

  @override
  Future<RequestDownloadResult> requestDownload({
    required String baseUrl,
    required String trackId,
    required String variantKey,
    required String origin,
  }) async {
    await gate.future;
    return const RequestDownloadSuccess(
      RequestDownloadResponse(
        result: DownloadResult.created,
        download: DownloadInfoResponse(
          jobId: 'job-1',
          trackId: 't1',
          state: 'queued',
          bytesDone: null,
          bytesTotal: null,
          percent: null,
          speedBps: null,
          etaS: null,
        ),
        version: _actionVersion,
      ),
    );
  }

  @override
  Future<CancelDownloadResult> cancelDownload({
    required String baseUrl,
    required String jobId,
  }) async {
    await gate.future;
    return const CancelDownloadSuccess(
      CancelDownloadResponse(result: 'cancelled', version: _actionVersion),
    );
  }

  @override
  Future<DownloadListResult> listDownloads({required String baseUrl}) async =>
      DownloadListSuccess(
        DownloadListResponse(
          items: <DownloadInfoResponse>[
            DownloadInfoResponse(
              jobId: 'job-1',
              trackId: listedTrackId!,
              state: 'queued',
              bytesDone: null,
              bytesTotal: null,
              percent: null,
              speedBps: null,
              etaS: null,
            ),
          ],
        ),
      );
}

void main() {
  setUp(() => FakeSignedInSession.userId = 'user-a');

  for (final TrackAction action in <TrackAction>[
    TrackAction.download,
    TrackAction.cancelDownload,
  ]) {
    testWidgets('${action.name}: si se sale de la pantalla con la respuesta en '
        'vuelo, el suelo de filas sube igual', (WidgetTester tester) async {
      final _GatedDownloads downloads = _GatedDownloads();
      late BuildContext pageContext;
      late WidgetRef pageRef;
      final ValueNotifier<bool> isPageShown = ValueNotifier<bool>(true);
      addTearDown(isPageShown.dispose);
      final ProviderContainer container = ProviderContainer(
        overrides: [
          ...quietDownloadsSync,
          platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
          sessionControllerProvider.overrideWith(FakeSignedInSession.new),
          catalogRepositoryProvider.overrideWithValue(
            FakeCatalogRepository(
              getAlbumHandler:
                  ({required String baseUrl, required String albumId}) async =>
                      AlbumDetailSuccess(buildAlbumDetailResponse()),
            ),
          ),
          downloadsRepositoryProvider.overrideWithValue(downloads),
          matchingRepositoryProvider.overrideWithValue(_ResolvedAutoMatching()),
          toastSchedulerProvider.overrideWithValue((_, _) {}),
          downloadTickSchedulerProvider.overrideWithValue((_, _) => () {}),
          albumPollSchedulerProvider.overrideWithValue((_, _) {}),
        ],
      );
      addTearDown(container.dispose);

      await tester.pumpWidget(
        UncontrolledProviderScope(
          container: container,
          child: MaterialApp(
            theme: MeloraTheme.mobile(),
            home: ValueListenableBuilder<bool>(
              valueListenable: isPageShown,
              builder: (BuildContext _, bool isShown, Widget? _) => isShown
                  ? Consumer(
                      builder:
                          (BuildContext context, WidgetRef ref, Widget? _) {
                            pageContext = context;
                            pageRef = ref;
                            return const Scaffold(body: Text('PAGE'));
                          },
                    )
                  : const Scaffold(body: Text('OTHER')),
            ),
          ),
        ),
      );
      await pageRef
          .read(serverCatalogControllerProvider.notifier)
          .loadAlbum('album-1');
      await tester.pump();
      final TrackListItem row = pageRef
          .read(serverCatalogControllerProvider)
          .albumDetailTrackList!
          .items
          .single;
      downloads.listedTrackId = row.track.id;

      handleTrackAction(pageContext, pageRef, row, action);
      await tester.pump();
      expect(container.read(downloadSyncStoreProvider).rowsFloor, isNull);

      isPageShown.value = false;
      await tester.pump();
      expect(find.text('OTHER'), findsOneWidget);
      downloads.gate.complete();
      await tester.pumpAndSettle();

      expect(
        container.read(downloadSyncStoreProvider).rowsFloor,
        _actionVersion,
      );
    });
  }
}
