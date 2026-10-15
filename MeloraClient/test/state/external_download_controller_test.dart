// Controlador del Download externo (M7 C6): un texto por código, el estado
// «en vuelo» por `video_id` y lo que la fila refleja tras un éxito.

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/downloads_responses.dart';
import 'package:melora_client/data/api/external_download_repository.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/state/external_download_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_external_download_repository.dart';

class _SessionWithServer extends SessionController {
  @override
  SessionState build() => const SessionState.initial().copyWith(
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

ProviderContainer _container(FakeExternalDownloadRepository repository) {
  final ProviderContainer container = ProviderContainer(
    overrides: [
      sessionControllerProvider.overrideWith(_SessionWithServer.new),
      externalDownloadRepositoryProvider.overrideWithValue(repository),
    ],
  );
  addTearDown(container.dispose);
  return container;
}

void main() {
  test('cada código estable tiene su propio mensaje', () {
    const List<ExternalDownloadErrorCode> stable = <ExternalDownloadErrorCode>[
      ExternalDownloadErrorCode.validationError,
      ExternalDownloadErrorCode.rateLimited,
      ExternalDownloadErrorCode.clickInFlight,
      ExternalDownloadErrorCode.dailyCapReached,
      ExternalDownloadErrorCode.tooManyActiveRequests,
      ExternalDownloadErrorCode.videoNotOfficial,
      ExternalDownloadErrorCode.videoDurationMissing,
      ExternalDownloadErrorCode.videoDetailsIncomplete,
      ExternalDownloadErrorCode.providerUnavailable,
      ExternalDownloadErrorCode.unavailable,
    ];
    final Set<String> messages = <String>{
      for (final ExternalDownloadErrorCode code in stable)
        externalDownloadMessageFor(code),
    };
    expect(messages.length, stable.length);
    // Solo la red real dice «no se pudo llegar al servidor».
    expect(messages, isNot(contains(AppStrings.downloadRequestFailed)));
    expect(
      externalDownloadMessageFor(ExternalDownloadErrorCode.network),
      AppStrings.downloadRequestFailed,
    );
  });

  test('un fallo muestra su mensaje y la fila queda libre', () async {
    final FakeExternalDownloadRepository repository =
        FakeExternalDownloadRepository(
          const ExternalDownloadFailure(
            ExternalDownloadErrorCode.dailyCapReached,
          ),
        );
    final ProviderContainer container = _container(repository);

    await container
        .read(externalDownloadControllerProvider.notifier)
        .request(videoId: 'vid-1', title: 'T');

    expect(
      container.read(toastControllerProvider).message,
      AppStrings.externalDownloadDailyCap,
    );
    final ExternalDownloadState state = container.read(
      externalDownloadControllerProvider,
    );
    expect(state.inFlightVideoIds, isEmpty);
    expect(state.availabilityByVideoId, isEmpty);
  });

  test('un éxito deja la fila en cola y avisa', () async {
    final FakeExternalDownloadRepository repository =
        FakeExternalDownloadRepository(acceptedExternalDownload);
    final ProviderContainer container = _container(repository);

    await container
        .read(externalDownloadControllerProvider.notifier)
        .request(videoId: 'vid-1', title: 'Song');

    expect(
      container
          .read(externalDownloadControllerProvider)
          .availabilityByVideoId['vid-1'],
      Availability.queued,
    );
    expect(
      container.read(toastControllerProvider).message,
      AppStrings.downloadStartedFor('Song'),
    );
  });

  test('un segundo toque en vuelo no hace otra petición', () async {
    final Completer<void> gate = Completer<void>();
    final FakeExternalDownloadRepository repository =
        FakeExternalDownloadRepository(acceptedExternalDownload, gate: gate);
    final ProviderContainer container = _container(repository);
    final ExternalDownloadController controller = container.read(
      externalDownloadControllerProvider.notifier,
    );

    final Future<bool> first = controller.request(videoId: 'vid-1', title: 'T');
    await Future<void>.delayed(Duration.zero);
    expect(
      container.read(externalDownloadControllerProvider).inFlightVideoIds,
      <String>{'vid-1'},
    );
    final bool second = await controller.request(videoId: 'vid-1', title: 'T');
    gate.complete();
    await first;
    final bool third = await controller.request(videoId: 'vid-1', title: 'T');

    expect(second, isFalse);
    expect(third, isFalse, reason: 'ya está pedida');
    expect(repository.videoIds, <String>['vid-1']);
  });

  test('accepted no dice si se creó o se unió; los otros dos resultados '
      'conservan su mensaje', () async {
    Future<String?> messageFor(DownloadResult result) async {
      final ProviderContainer container = _container(
        FakeExternalDownloadRepository(
          ExternalDownloadSuccess(
            RequestDownloadResponse(
              result: result,
              download: const DownloadInfoResponse(
                jobId: 'j',
                trackId: 't',
                state: 'queued',
                bytesDone: null,
                bytesTotal: null,
                percent: null,
                speedBps: null,
                etaS: null,
              ),
            ),
          ),
        ),
      );
      await container
          .read(externalDownloadControllerProvider.notifier)
          .request(videoId: 'vid-1', title: 'Song');
      return container.read(toastControllerProvider).message;
    }

    expect(
      await messageFor(DownloadResult.accepted),
      AppStrings.downloadStartedFor('Song'),
    );
    expect(
      await messageFor(DownloadResult.alreadyInPool),
      AppStrings.downloadAlreadyOnServer('Song'),
    );
    expect(
      await messageFor(DownloadResult.previousFailureSkipped),
      AppStrings.downloadPreviousFailureSkipped('Song'),
    );
  });
}
