/// Misma costura que `download_result_syncs_catalog_row_test.dart`, pero
/// para cancelar: `_cancelRealDownload` (`detail_scaffold.dart`) llama a
/// `serverCatalogControllerProvider.applyCancelResult(trackId)` para que la
/// fila del álbum vuelva a `notAvailable` en cuanto el servidor confirma la
/// cancelación, sin esperar al siguiente sondeo. Esta prueba monta un álbum
/// de verdad cargado y dispara la acción desde la UI; lo que se afirma es la
/// **fila**, no el toast -- si alguien rompe o retira la llamada a
/// `applyCancelResult`, esta prueba es la que lo nota.
library;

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
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/features/detail/detail_scaffold.dart';
import 'package:melora_client/state/server_catalog_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';

import '../support/fake_catalog_repository.dart';

class _FixedDownloadsRepository implements DownloadsRepository {
  _FixedDownloadsRepository();

  @override
  Future<RequestDownloadResult> requestDownload({
    required String baseUrl,
    required String trackId,
    required String variantKey,
    required String origin,
  }) async => const RequestDownloadFailure(DownloadsErrorCode.invalidResponse);

  @override
  Future<CancelDownloadResult> cancelDownload({
    required String baseUrl,
    required String jobId,
  }) async =>
      const CancelDownloadSuccess(CancelDownloadResponse(result: 'cancelled'));

  @override
  Future<DownloadListResult> listDownloads({required String baseUrl}) async =>
      const DownloadListSuccess(
        DownloadListResponse(
          items: <DownloadInfoResponse>[
            DownloadInfoResponse(
              jobId: 'job-1',
              trackId: 'track-1',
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

class _SessionWithServer extends SessionController {
  @override
  SessionState build() {
    return const SessionState.initial().copyWith(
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
    );
  }
}

void main() {
  testWidgets(
    'pulsar Cancel download actualiza la fila del álbum cargado, no solo '
    'el toast',
    (WidgetTester tester) async {
      final _FixedDownloadsRepository downloads = _FixedDownloadsRepository();

      late BuildContext pageContext;
      late WidgetRef pageRef;
      await tester.pumpWidget(
        ProviderScope(
          overrides: [
            platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
            sessionControllerProvider.overrideWith(_SessionWithServer.new),
            catalogRepositoryProvider.overrideWithValue(
              FakeCatalogRepository(
                getAlbumHandler:
                    ({
                      required String baseUrl,
                      required String albumId,
                    }) async => AlbumDetailSuccess(
                      buildAlbumDetailResponse(
                        availability: Availability.queued,
                      ),
                    ),
              ),
            ),
            downloadsRepositoryProvider.overrideWithValue(downloads),
            toastSchedulerProvider.overrideWithValue((_, _) {}),
            // La fila arranca en `queued` (viva): `loadAlbum` programaría el
            // sondeo real de 10 s sin este override, igual que en
            // `download_result_syncs_catalog_row_test.dart`.
            albumPollSchedulerProvider.overrideWithValue((_, _) {}),
          ],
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

      final TrackListItem rowBefore = pageRef
          .read(serverCatalogControllerProvider)
          .albumDetailTrackList!
          .items
          .single;
      expect(rowBefore.track.id, 'track-1');
      expect(rowBefore.availability, Availability.queued);

      handleTrackAction(
        pageContext,
        pageRef,
        rowBefore,
        TrackAction.cancelDownload,
      );
      await tester.pumpAndSettle();

      final TrackListItem rowAfter = pageRef
          .read(serverCatalogControllerProvider)
          .albumDetailTrackList!
          .items
          .single;
      expect(
        rowAfter.availability,
        Availability.notAvailable,
        reason:
            'cancelar de verdad tiene que devolver la fila a notAvailable, '
            'no dejarla en Queued mientras el toast ya dice otra cosa',
      );
    },
  );
}
