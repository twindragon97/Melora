/// "Cancel download" del menú de pista, cableado de verdad (M13).
///
/// El defecto medido por el owner: pulsación larga en la fila -> hoja ->
/// "Cancel download" mostraba «Download request cancelled» y la fila seguía
/// en `Queued`, sin que ninguna petición saliera -- `downloads.cancelRequest`
/// era el controlador simulado de M0, mudo si la pista no estaba en su
/// lista en memoria. Estas pruebas fijan que, hoy, cancelar pasa por
/// `GET /me/downloads` (para resolver el `job_id` de esta pista) y
/// `POST /me/downloads/{job_id}/cancel`, y que el toast de éxito solo sale
/// cuando el servidor confirmó los dos pasos.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/downloads_repository.dart';
import 'package:melora_client/data/api/downloads_responses.dart';
import 'package:melora_client/domain/artwork.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/features/detail/detail_scaffold.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

/// Un repositorio de descargas falso que graba con qué se le llamó a cada
/// ruta y responde lo que la prueba le pida, por separado para listar y
/// para cancelar -- necesario porque el cable bajo prueba encadena las dos.
class _FakeDownloadsRepository implements DownloadsRepository {
  _FakeDownloadsRepository({
    required this.listResult,
    this.cancelResult = const CancelDownloadFailure(
      DownloadsErrorCode.invalidResponse,
    ),
  });

  final DownloadListResult listResult;
  final CancelDownloadResult cancelResult;

  int listCalls = 0;
  int cancelCalls = 0;
  String? lastCancelledJobId;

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
  }) async {
    cancelCalls++;
    lastCancelledJobId = jobId;
    return cancelResult;
  }

  @override
  Future<DownloadListResult> listDownloads({required String baseUrl}) async {
    listCalls++;
    return listResult;
  }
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

TrackListItem _queuedItem() {
  const Track track = Track(
    id: 'track-1',
    title: 'Halcyon Drift',
    artistId: 'artist-1',
    artistName: 'Nebula Choir',
    albumId: 'album-1',
    albumName: 'Glass Orbit',
    duration: Duration(minutes: 3, seconds: 20),
    artworkId: 'art-1',
    isLiked: false,
    trackNumber: 1,
    isExplicit: false,
    variantKey: 'variant-xyz',
  );
  return const TrackListItem(
    track: track,
    artwork: Artwork(id: 'art-1'),
    availability: Availability.queued,
    playbackState: PlaybackState.idle,
    duration: Duration(minutes: 3, seconds: 20),
    availableActions: <TrackAction>[
      TrackAction.cancelDownload,
      TrackAction.reprioritise,
    ],
  );
}

Future<(BuildContext, WidgetRef)> _pump(
  WidgetTester tester, {
  required DownloadsRepository downloads,
}) async {
  late BuildContext pageContext;
  late WidgetRef pageRef;
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
        downloadsRepositoryProvider.overrideWithValue(downloads),
        sessionControllerProvider.overrideWith(_SessionWithServer.new),
        // Mismo motivo que en `download_button_wiring_test.dart`: sin esto,
        // el temporizador real del toast queda pendiente tras
        // `pumpAndSettle` y el framework lo reporta como fuga.
        toastSchedulerProvider.overrideWithValue((_, _) {}),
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
  return (pageContext, pageRef);
}

void main() {
  testWidgets(
    'éxito: resuelve el job_id con listDownloads y cancela con él; el '
    'toast solo sale tras el 200 de cancelar',
    (WidgetTester tester) async {
      final _FakeDownloadsRepository downloads = _FakeDownloadsRepository(
        listResult: const DownloadListSuccess(
          DownloadListResponse(
            items: <DownloadInfoResponse>[
              DownloadInfoResponse(
                jobId: 'job-from-another-session',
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
        ),
        cancelResult: const CancelDownloadSuccess(
          CancelDownloadResponse(result: 'cancelled'),
        ),
      );
      final (BuildContext context, WidgetRef ref) = await _pump(
        tester,
        downloads: downloads,
      );

      handleTrackAction(
        context,
        ref,
        _queuedItem(),
        TrackAction.cancelDownload,
      );
      await tester.pumpAndSettle();

      expect(downloads.listCalls, 1);
      expect(
        downloads.lastCancelledJobId,
        'job-from-another-session',
        reason:
            'el job_id tiene que salir de listDownloads, no de un estado '
            'guardado en esta sesión -- esta descarga "llegó" desde otra',
      );
      expect(downloads.cancelCalls, 1);
      expect(
        ref.read(toastControllerProvider).message,
        AppStrings.downloadCancelled,
      );
    },
  );

  testWidgets(
    'no se encuentra en listDownloads: no llama a cancelar y no dice '
    '"cancelado"',
    (WidgetTester tester) async {
      final _FakeDownloadsRepository downloads = _FakeDownloadsRepository(
        listResult: const DownloadListSuccess(
          DownloadListResponse(items: <DownloadInfoResponse>[]),
        ),
      );
      final (BuildContext context, WidgetRef ref) = await _pump(
        tester,
        downloads: downloads,
      );

      handleTrackAction(
        context,
        ref,
        _queuedItem(),
        TrackAction.cancelDownload,
      );
      await tester.pumpAndSettle();

      expect(
        downloads.cancelCalls,
        0,
        reason: 'sin job propio que coincida, no hay nada que cancelar',
      );
      expect(
        ref.read(toastControllerProvider).message,
        AppStrings.downloadCancelNothingToCancel,
      );
    },
  );

  testWidgets(
    'listDownloads falla (red): no llama a cancelar y no dice "cancelado"',
    (WidgetTester tester) async {
      final _FakeDownloadsRepository downloads = _FakeDownloadsRepository(
        listResult: const DownloadListFailure(DownloadsErrorCode.network),
      );
      final (BuildContext context, WidgetRef ref) = await _pump(
        tester,
        downloads: downloads,
      );

      handleTrackAction(
        context,
        ref,
        _queuedItem(),
        TrackAction.cancelDownload,
      );
      await tester.pumpAndSettle();

      expect(downloads.cancelCalls, 0);
      final String? message = ref.read(toastControllerProvider).message;
      expect(message, AppStrings.downloadCancelFailed);
      expect(message, isNot(contains('cancelled')));
    },
  );

  testWidgets(
    'cancelDownload falla (red) tras encontrar el job: no dice "cancelado"',
    (WidgetTester tester) async {
      final _FakeDownloadsRepository downloads = _FakeDownloadsRepository(
        listResult: const DownloadListSuccess(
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
        ),
        cancelResult: const CancelDownloadFailure(DownloadsErrorCode.network),
      );
      final (BuildContext context, WidgetRef ref) = await _pump(
        tester,
        downloads: downloads,
      );

      handleTrackAction(
        context,
        ref,
        _queuedItem(),
        TrackAction.cancelDownload,
      );
      await tester.pumpAndSettle();

      expect(downloads.cancelCalls, 1);
      final String? message = ref.read(toastControllerProvider).message;
      expect(message, AppStrings.downloadCancelFailed);
      expect(message, isNot(AppStrings.downloadCancelled));
    },
  );

  testWidgets(
    '403 al cancelar (sin downloads.manage.own): mensaje de permiso, no '
    '"cancelado"',
    (WidgetTester tester) async {
      final _FakeDownloadsRepository downloads = _FakeDownloadsRepository(
        listResult: const DownloadListSuccess(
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
        ),
        cancelResult: const CancelDownloadFailure(
          DownloadsErrorCode.forbidden,
        ),
      );
      final (BuildContext context, WidgetRef ref) = await _pump(
        tester,
        downloads: downloads,
      );

      handleTrackAction(
        context,
        ref,
        _queuedItem(),
        TrackAction.cancelDownload,
      );
      await tester.pumpAndSettle();

      expect(
        ref.read(toastControllerProvider).message,
        AppStrings.downloadCancelNotAllowed,
      );
    },
  );
}
