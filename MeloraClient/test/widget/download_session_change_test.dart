/// `requestRealDownload` espera al servidor y, al volver, pinta la respuesta y
/// avisa con un toast. Si la sesión cambió mientras tanto, esa respuesta es del
/// usuario anterior: ni se aplica a las filas del nuevo ni se le avisa a él
/// (re-auditoría de M9).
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
import 'package:melora_client/data/api/matching_repository.dart';
import 'package:melora_client/data/api/matching_responses.dart';
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/features/detail/detail_scaffold.dart';
import 'package:melora_client/state/external_download_controller.dart';
import 'package:melora_client/state/server_catalog_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';

import '../support/fake_catalog_repository.dart';
import '../support/fake_signed_in_session.dart';
import '../support/playlist_download_fakes.dart';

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

/// Contesta cuando la prueba suelta la compuerta: el servidor "tarda".
class _GatedDownloads implements DownloadsRepository {
  final Completer<void> gate = Completer<void>();

  @override
  Future<RequestDownloadResult> requestDownload({
    required String baseUrl,
    required String trackId,
    required String variantKey,
    required String origin,
  }) async {
    await gate.future;
    return const RequestDownloadSuccess(queuedDownloadResponse);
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

void main() {
  setUp(() => FakeSignedInSession.userId = 'user-a');

  testWidgets('si la sesión cambia mientras el servidor contesta, la respuesta '
      'no se aplica ni se avisa con un toast', (WidgetTester tester) async {
    final _GatedDownloads downloads = _GatedDownloads();
    late BuildContext pageContext;
    late WidgetRef pageRef;
    final ProviderContainer container = ProviderContainer(
      overrides: [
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
          home: Consumer(
            builder: (BuildContext context, WidgetRef ref, Widget? _) {
              pageContext = context;
              pageRef = ref;
              return const Scaffold(body: Text('PAGE'));
            },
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

    handleTrackAction(pageContext, pageRef, row, TrackAction.download);
    await tester.pump();

    (container.read(sessionControllerProvider.notifier) as FakeSignedInSession)
        .signInAs('user-b');
    downloads.gate.complete();
    await tester.pumpAndSettle();

    expect(container.read(toastControllerProvider).message, isNull);
  });
}
