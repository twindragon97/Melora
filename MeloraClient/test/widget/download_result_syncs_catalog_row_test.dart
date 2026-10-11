/// La junta que M13 dejó sin proteger: `requestRealDownload` (`detail_
/// scaffold.dart`) llama a
/// `serverCatalogControllerProvider.applyDownloadResult(trackId, response)`
/// para que la fila del álbum refleje de inmediato lo que el servidor acaba
/// de responder, sin volver a preguntar nada.
///
/// Medido por el owner: cambiar esa llamada para que pase un `trackId` que
/// no existe en el álbum cargado -- es decir, borrar en la práctica el efecto
/// de esa línea -- deja la batería entera en verde, porque las pruebas
/// existentes prueban cada lado de la costura por separado:
/// - `test/state/server_catalog_controller_test.dart` llama a
///   `applyDownloadResult` directamente (nivel de controlador).
/// - `test/widget/download_button_wiring_test.dart` comprueba el toast, con
///   el catálogo sin un álbum real cargado (la lista de pistas del
///   controlador es `null`, así que `applyDownloadResult` no tiene nada que
///   tocar).
///
/// Esta prueba monta las dos mitades juntas: un álbum de verdad cargado en
/// `ServerCatalogController` (como hace `server_catalog_controller_test.dart`)
/// y la acción disparada desde la UI (como hace
/// `download_button_wiring_test.dart`). Lo que se afirma es la **fila**, no
/// el toast: si alguien rompe o retira la llamada a `applyDownloadResult`,
/// esta prueba es la única que lo nota.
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
import 'package:melora_client/data/api/matching_repository.dart';
import 'package:melora_client/data/api/matching_responses.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/features/detail/detail_scaffold.dart';
import 'package:melora_client/state/server_catalog_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';

import '../support/fake_catalog_repository.dart';

/// Resuelve siempre sola (`resolved_auto`): el camino que deja seguir a
/// `requestRealDownload` sin pasar por la hoja de elección manual.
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

/// Repositorio de descargas con una respuesta fija: no deriva nada de lo
/// que la prueba le manda, solo graba la última llamada para que la prueba
/// pueda comprobar con qué se la invocó.
class _FixedResponseDownloadsRepository implements DownloadsRepository {
  _FixedResponseDownloadsRepository(this._response);

  final RequestDownloadResult _response;

  @override
  Future<RequestDownloadResult> requestDownload({
    required String baseUrl,
    required String trackId,
    required String variantKey,
    required String origin,
  }) async => _response;

  @override
  Future<CancelDownloadResult> cancelDownload({
    required String baseUrl,
    required String jobId,
  }) async => const CancelDownloadFailure(DownloadsErrorCode.invalidResponse);

  @override
  Future<DownloadListResult> listDownloads({required String baseUrl}) async =>
      const DownloadListFailure(DownloadsErrorCode.invalidResponse);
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
    'pulsar Download actualiza la fila del álbum cargado, no solo el toast',
    (WidgetTester tester) async {
      final _FixedResponseDownloadsRepository downloads =
          _FixedResponseDownloadsRepository(
            const RequestDownloadSuccess(
              RequestDownloadResponse(
                result: DownloadResult.created,
                download: DownloadInfoResponse(
                  jobId: 'job-1',
                  trackId: 'track-1',
                  state: 'queued',
                  bytesDone: null,
                  bytesTotal: null,
                  percent: null,
                  speedBps: null,
                  etaS: null,
                ),
              ),
            ),
          );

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
                    }) async => AlbumDetailSuccess(buildAlbumDetailResponse()),
              ),
            ),
            downloadsRepositoryProvider.overrideWithValue(downloads),
            matchingRepositoryProvider.overrideWithValue(
              _ResolvedAutoMatching(),
            ),
            // Igual que en download_button_wiring_test.dart: sin esto, el
            // temporizador real del toast queda pendiente tras
            // `pumpAndSettle` y el framework lo reporta como fuga.
            toastSchedulerProvider.overrideWithValue((_, _) {}),
            // Esta prueba deja la fila en `queued`, así que `applyDownloadResult`
            // arranca el sondeo de ADR-0009 §1 (`_scheduleNextAlbumPollIfNeeded`):
            // sin este override, programaría un `Timer` real de 10 s
            // (`kAlbumPollInterval`) que `pumpAndSettle` reportaría como la
            // misma clase de fuga que el comentario de arriba ya evita para
            // el toast.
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

      // Álbum de verdad cargado en el controlador -- sin esto,
      // `applyDownloadResult` no tendría ninguna fila que tocar y la prueba
      // no cubriría nada.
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
      expect(rowBefore.availability, Availability.notAvailable);

      handleTrackAction(pageContext, pageRef, rowBefore, TrackAction.download);
      await tester.pumpAndSettle();

      final TrackListItem rowAfter = pageRef
          .read(serverCatalogControllerProvider)
          .albumDetailTrackList!
          .items
          .single;
      expect(
        rowAfter.availability,
        Availability.queued,
        reason:
            'la fila tiene que reflejar la respuesta del servidor, no '
            'quedarse como estaba mientras el toast ya dice otra cosa',
      );
    },
  );
}
