/// M14 C3c: el "Try again" de una fila fallida (`TrackAction.retryDownload`)
/// pide de verdad `on_failed: retry` y pinta la respuesta en la fila.
///
/// C3b sustituyó el reintento simulado por `requestRealDownload(retryFailed:
/// true)`; ninguna prueba ejercitaba esa rama. Se monta Liked Songs con una
/// fila `failed` y la acción se dispara con `handleTrackAction`, el único
/// despachador de ambos shells (la píldora de escritorio y el menú móvil
/// acaban en él).
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/downloads_repository.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/data/api/matching_repository.dart';
import 'package:melora_client/data/api/matching_responses.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/features/detail/detail_scaffold.dart';
import 'package:melora_client/features/library/library_index_screens.dart';
import 'package:melora_client/state/external_download_controller.dart';
import 'package:melora_client/state/liked_songs_controller.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/server_catalog_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_library_saves_repository.dart';
import '../support/fake_liked_view_sort_store.dart';
import '../support/fake_record_store.dart';
import '../support/playlist_download_fakes.dart';
import '../support/playlist_rows.dart';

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

typedef _Call = (String trackId, String variantKey, String origin);

/// Un único doble para los dos contratos: graba qué método se llamó y con qué.
class _RecordingDownloads
    implements DownloadsRepository, DownloadRetryRepository {
  _RecordingDownloads(this.result);

  final RequestDownloadResult result;
  final List<_Call> plainCalls = <_Call>[];
  final List<_Call> retryCalls = <_Call>[];

  @override
  Future<RequestDownloadResult> requestDownload({
    required String baseUrl,
    required String trackId,
    required String variantKey,
    required String origin,
  }) async {
    plainCalls.add((trackId, variantKey, origin));
    return result;
  }

  @override
  Future<RequestDownloadResult> retryFailedDownload({
    required String baseUrl,
    required String trackId,
    required String variantKey,
    required String origin,
  }) async {
    retryCalls.add((trackId, variantKey, origin));
    return result;
  }

  @override
  Future<CancelDownloadResult> cancelDownload({
    required String baseUrl,
    required String jobId,
  }) async => const CancelDownloadFailure(DownloadsErrorCode.invalidResponse);

  @override
  Future<DownloadListResult> listDownloads({required String baseUrl}) async =>
      const DownloadListFailure(DownloadsErrorCode.invalidResponse);
}

class _AuthenticatedSession extends SessionController {
  @override
  SessionState build() => const SessionState(
    phase: ConnectionPhase.authenticated,
    server: ServerInfo(
      serverName: 'Melora',
      url: 'http://melora.test',
      productId: 'melora',
      apiVersion: 'v1',
      minimumClientVersion: '1.0.0',
      authenticationRequired: true,
      serverVersion: '1.4.0',
      serverFeatures: <String>[],
    ),
    permissions: <Permission>{Permission.downloadsRequest},
    rememberDevice: false,
    activeSessions: <Session>[],
  );
}

LikedTrackEntry _failedEntry() => LikedTrackEntry(
  addedAt: DateTime.utc(2026, 10, 18),
  row: buildPlaylistEntry(
    'liked-t1',
    't1',
    availability: Availability.failed,
  ).row,
);

class _Harness {
  _Harness(this.container, this.context, this.ref, this.row);

  final ProviderContainer container;
  final BuildContext context;
  final WidgetRef ref;
  final TrackListItem row;

  Availability get availability => container
      .read(likedSongsControllerProvider)
      .entries
      .single
      .row
      .availability;

  String? get toast => container.read(toastControllerProvider).message;
}

Future<_Harness> _pump(
  WidgetTester tester,
  _RecordingDownloads downloads,
) async {
  late BuildContext pageContext;
  late WidgetRef pageRef;
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = const Size(412, 915);
  addTearDown(tester.view.reset);

  final ProviderContainer container = ProviderContainer(
    overrides: [
      platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
      sessionControllerProvider.overrideWith(_AuthenticatedSession.new),
      librarySavesRepositoryProvider.overrideWithValue(
        FakeLibrarySavesRepository(
          likedTrackIds: <String>{'t1'},
          likedEntries: <LikedTrackEntry>[_failedEntry()],
        ),
      ),
      likedViewSortStoreProvider.overrideWithValue(FakeLikedViewSortStore()),
      listenOutboxStoreProvider.overrideWithValue(FakeRecordStore()),
      playbackSchedulerProvider.overrideWithValue((_, _) {}),
      downloadsRepositoryProvider.overrideWithValue(downloads),
      downloadRetryRepositoryProvider.overrideWithValue(downloads),
      matchingRepositoryProvider.overrideWithValue(_ResolvedAutoMatching()),
      toastSchedulerProvider.overrideWithValue((_, _) {}),
      downloadTickSchedulerProvider.overrideWithValue((_, _) => () {}),
      albumPollSchedulerProvider.overrideWithValue(ManualPollScheduler().call),
    ],
  );
  addTearDown(container.dispose);

  await tester.pumpWidget(
    UncontrolledProviderScope(
      container: container,
      child: MaterialApp(
        theme: MeloraTheme.mobile(),
        home: Consumer(
          builder: (BuildContext context, WidgetRef ref, Widget? _) {
            pageContext = context;
            pageRef = ref;
            return const LikedSongsScreen();
          },
        ),
      ),
    ),
  );
  for (int i = 0; i < 10; i++) {
    await tester.pump(const Duration(milliseconds: 100));
  }
  final TrackListItem row = trackListItemFromResponse(
    container.read(likedSongsControllerProvider).entries.single.row,
  );
  return _Harness(container, pageContext, pageRef, row);
}

void main() {
  testWidgets('Try again llama a retryFailedDownload con id y variante de la '
      'fila, y nunca al requestDownload simple; la fila cambia y sale el '
      'toast de éxito', (WidgetTester tester) async {
    final _RecordingDownloads downloads = _RecordingDownloads(
      const RequestDownloadSuccess(queuedDownloadResponse),
    );
    final _Harness h = await _pump(tester, downloads);
    expect(h.availability, Availability.failed);

    handleTrackAction(h.context, h.ref, h.row, TrackAction.retryDownload);
    await tester.pumpAndSettle();

    expect(downloads.plainCalls, isEmpty);
    expect(downloads.retryCalls, <_Call>[
      ('t1', h.row.track.variantKey, explicitDownloadOrigin),
    ]);
    expect(h.availability, Availability.queued);
    expect(h.toast, AppStrings.downloadRequestedFor(h.row.track.title));
  });

  testWidgets(
    'un fallo del servidor al reintentar da su toast y no toca la fila',
    (WidgetTester tester) async {
      final _RecordingDownloads downloads = _RecordingDownloads(
        const RequestDownloadFailure(DownloadsErrorCode.quotaExceeded),
      );
      final _Harness h = await _pump(tester, downloads);

      handleTrackAction(h.context, h.ref, h.row, TrackAction.retryDownload);
      await tester.pumpAndSettle();

      expect(downloads.retryCalls, hasLength(1));
      expect(downloads.plainCalls, isEmpty);
      expect(h.availability, Availability.failed);
      expect(h.toast, AppStrings.downloadQuotaExceeded);
    },
  );

  testWidgets('Download simple sigue yendo a requestDownload, sin reintento', (
    WidgetTester tester,
  ) async {
    final _RecordingDownloads downloads = _RecordingDownloads(
      const RequestDownloadSuccess(queuedDownloadResponse),
    );
    final _Harness h = await _pump(tester, downloads);

    handleTrackAction(h.context, h.ref, h.row, TrackAction.download);
    await tester.pumpAndSettle();

    expect(downloads.retryCalls, isEmpty);
    expect(downloads.plainCalls, <_Call>[
      ('t1', h.row.track.variantKey, explicitDownloadOrigin),
    ]);
    expect(h.availability, Availability.queued);
  });
}
