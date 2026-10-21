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
import '../support/manual_refresh_scheduler.dart';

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

/// Planificador falso: guarda los pulsos para dispararlos a mano y cuenta
/// cuántos se han cancelado.
class _FakeScheduler {
  final List<void Function()> ticks = <void Function()>[];
  final List<Duration> intervals = <Duration>[];
  int cancelled = 0;

  void Function() call(Duration interval, void Function() onTick) {
    intervals.add(interval);
    ticks.add(onTick);
    return () => cancelled++;
  }

  Future<void> pulse([int index = 0]) async {
    ticks[index]();
    await Future<void>.delayed(Duration.zero);
  }
}

ManualRefreshScheduler _refresh = ManualRefreshScheduler();

ProviderContainer _pollingContainer(
  FakeExternalDownloadRepository repository,
  _FakeScheduler scheduler,
) {
  _refresh = ManualRefreshScheduler();
  final ProviderContainer container = ProviderContainer(
    overrides: [
      sessionControllerProvider.overrideWith(_SessionWithServer.new),
      externalDownloadRepositoryProvider.overrideWithValue(repository),
      downloadTickSchedulerProvider.overrideWithValue(scheduler.call),
      externalRefreshDelaySchedulerProvider.overrideWithValue(_refresh.call),
    ],
  );
  addTearDown(container.dispose);
  return container;
}

Availability? _rowOf(ProviderContainer container) => container
    .read(externalDownloadControllerProvider)
    .availabilityByVideoId['vid-1'];

void main() {
  test('sondeo: queued, downloading y available actualizan la fila y paran',
      () async {
    final FakeExternalDownloadRepository repository =
        FakeExternalDownloadRepository(acceptedExternalDownload)
          ..pollResults = <ExternalDownloadPollResult>[
            jobInState('queued'),
            jobInState('downloading'),
            jobInState('available'),
          ];
    final _FakeScheduler scheduler = _FakeScheduler();
    final ProviderContainer container = _pollingContainer(
      repository,
      scheduler,
    );
    await container
        .read(externalDownloadControllerProvider.notifier)
        .request(videoId: 'vid-1', title: 'T');

    expect(scheduler.intervals, <Duration>[const Duration(seconds: 2)]);
    expect(_rowOf(container), Availability.queued);
    await scheduler.pulse();
    expect(_rowOf(container), Availability.queued);
    await scheduler.pulse();
    expect(_rowOf(container), Availability.downloading);
    expect(scheduler.cancelled, 0);
    await scheduler.pulse();
    expect(_rowOf(container), Availability.available);
    expect(scheduler.cancelled, 1);
    expect(repository.polledJobIds, hasLength(3));
  });

  test('sondeo: solo available cuenta como descarga completada', () async {
    final FakeExternalDownloadRepository repository =
        FakeExternalDownloadRepository(acceptedExternalDownload)
          ..pollResults = <ExternalDownloadPollResult>[
            jobInState('downloading'),
            jobInState('available'),
          ];
    final _FakeScheduler scheduler = _FakeScheduler();
    final ProviderContainer container = _pollingContainer(
      repository,
      scheduler,
    );
    await container
        .read(externalDownloadControllerProvider.notifier)
        .request(videoId: 'vid-1', title: 'T');

    await scheduler.pulse();
    expect(container.read(externalDownloadCompletionsProvider), 0);
    await scheduler.pulse();
    expect(container.read(externalDownloadCompletionsProvider), 0);
    _refresh.elapse();
    expect(container.read(externalDownloadCompletionsProvider), 1);
  });

  test('alreadyInPool cuenta una descarga completada y no arranca sondeo',
      () async {
    final FakeExternalDownloadRepository repository =
        FakeExternalDownloadRepository(
          const ExternalDownloadSuccess(
            RequestDownloadResponse(
              result: DownloadResult.alreadyInPool,
              download: DownloadInfoResponse(
                jobId: '123e4567-e89b-12d3-a456-426614174000',
                trackId: 'track-1',
                state: 'available',
                bytesDone: null,
                bytesTotal: null,
                percent: null,
                speedBps: null,
                etaS: null,
              ),
            ),
          ),
        );
    final _FakeScheduler scheduler = _FakeScheduler();
    final ProviderContainer container = _pollingContainer(
      repository,
      scheduler,
    );
    await container
        .read(externalDownloadControllerProvider.notifier)
        .request(videoId: 'vid-1', title: 'T');

    _refresh.elapse();
    expect(container.read(externalDownloadCompletionsProvider), 1);
    expect(scheduler.ticks, isEmpty);
  });

  test('varias descargas dentro de la ventana suben el contador una vez',
      () async {
    final ProviderContainer container = _pollingContainer(
      FakeExternalDownloadRepository(acceptedExternalDownload),
      _FakeScheduler(),
    );
    final ExternalDownloadCompletions completions = container.read(
      externalDownloadCompletionsProvider.notifier,
    );

    completions.increment();
    completions.increment();
    completions.increment();
    expect(container.read(externalDownloadCompletionsProvider), 0);
    expect(_refresh.delays, everyElement(externalRefreshWindow));
    _refresh.elapse();
    expect(container.read(externalDownloadCompletionsProvider), 1);
  });

  test('sondeo: un 404 tras un estado no terminal quita la fila y permite '
      'pedirla otra vez', () async {
    final FakeExternalDownloadRepository repository =
        FakeExternalDownloadRepository(acceptedExternalDownload)
          ..pollResults = <ExternalDownloadPollResult>[
            jobInState('downloading'),
            const ExternalDownloadPollGone(),
          ];
    final _FakeScheduler scheduler = _FakeScheduler();
    final ProviderContainer container = _pollingContainer(
      repository,
      scheduler,
    );
    final ExternalDownloadController controller = container.read(
      externalDownloadControllerProvider.notifier,
    );
    await controller.request(videoId: 'vid-1', title: 'T');

    await scheduler.pulse();
    expect(_rowOf(container), Availability.downloading);
    await scheduler.pulse();

    expect(scheduler.cancelled, 1);
    expect(
      container
          .read(externalDownloadControllerProvider)
          .availabilityByVideoId
          .containsKey('vid-1'),
      isFalse,
    );
    expect(await controller.request(videoId: 'vid-1', title: 'T'), isTrue);
    expect(repository.videoIds, <String>['vid-1', 'vid-1']);
  });

  test('sondeo: un fallo transitorio no para y el siguiente pulso sigue',
      () async {
    final FakeExternalDownloadRepository repository =
        FakeExternalDownloadRepository(acceptedExternalDownload)
          ..pollResults = <ExternalDownloadPollResult>[
            const ExternalDownloadPollRetry(),
            jobInState('failed'),
          ];
    final _FakeScheduler scheduler = _FakeScheduler();
    final ProviderContainer container = _pollingContainer(
      repository,
      scheduler,
    );
    await container
        .read(externalDownloadControllerProvider.notifier)
        .request(videoId: 'vid-1', title: 'T');

    await scheduler.pulse();
    expect(scheduler.cancelled, 0);
    expect(_rowOf(container), Availability.queued);
    await scheduler.pulse();
    expect(_rowOf(container), Availability.failed);
    expect(scheduler.cancelled, 1);
  });

  test('sondeo: cerrar sesión con un pulso en vuelo no escribe nada después',
      () async {
    final FakeExternalDownloadRepository repository =
        FakeExternalDownloadRepository(acceptedExternalDownload)
          ..pollResults = <ExternalDownloadPollResult>[jobInState('available')]
          ..pollGate = Completer<void>();
    final _FakeScheduler scheduler = _FakeScheduler();
    final ProviderContainer container = _pollingContainer(
      repository,
      scheduler,
    );
    await container
        .read(externalDownloadControllerProvider.notifier)
        .request(videoId: 'vid-1', title: 'T');
    await scheduler.pulse();
    expect(repository.polledJobIds, hasLength(1));

    // Cierre de sesión: se invalida el provider mientras la lectura vuela.
    container.invalidate(externalDownloadControllerProvider);
    expect(scheduler.cancelled, 1);
    repository.pollGate!.complete();
    await Future<void>.delayed(Duration.zero);

    expect(_rowOf(container), isNull);
  });

  test('sondeo: un pulso no se solapa con una lectura aún en vuelo', () async {
    final FakeExternalDownloadRepository repository =
        FakeExternalDownloadRepository(acceptedExternalDownload)
          ..pollResults = <ExternalDownloadPollResult>[jobInState('downloading')]
          ..pollGate = Completer<void>();
    final _FakeScheduler scheduler = _FakeScheduler();
    final ProviderContainer container = _pollingContainer(
      repository,
      scheduler,
    );
    await container
        .read(externalDownloadControllerProvider.notifier)
        .request(videoId: 'vid-1', title: 'T');

    await scheduler.pulse();
    await scheduler.pulse();

    expect(repository.polledJobIds, hasLength(1));
  });

  test('sondeo: tras el primer minuto el intervalo pasa a 10 s', () async {
    final FakeExternalDownloadRepository repository =
        FakeExternalDownloadRepository(acceptedExternalDownload)
          ..pollResults = <ExternalDownloadPollResult>[jobInState('queued')];
    final _FakeScheduler scheduler = _FakeScheduler();
    final ProviderContainer container = _pollingContainer(
      repository,
      scheduler,
    );
    await container
        .read(externalDownloadControllerProvider.notifier)
        .request(videoId: 'vid-1', title: 'T');

    for (int i = 0; i < 29; i++) {
      await scheduler.pulse();
    }
    expect(scheduler.intervals, <Duration>[const Duration(seconds: 2)]);
    await scheduler.pulse();

    expect(scheduler.intervals, <Duration>[
      const Duration(seconds: 2),
      const Duration(seconds: 10),
    ]);
    expect(scheduler.cancelled, 1);
    // El pulso lento sigue sondeando.
    await scheduler.pulse(1);
    expect(repository.polledJobIds, hasLength(31));
  });

  test('sondeo: un job_id que no es UUID no arranca el sondeo', () async {
    final FakeExternalDownloadRepository repository =
        FakeExternalDownloadRepository(
          const ExternalDownloadSuccess(
            RequestDownloadResponse(
              result: DownloadResult.accepted,
              download: DownloadInfoResponse(
                jobId: '../../admin',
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
        );
    final _FakeScheduler scheduler = _FakeScheduler();
    final ProviderContainer container = _pollingContainer(
      repository,
      scheduler,
    );
    await container
        .read(externalDownloadControllerProvider.notifier)
        .request(videoId: 'vid-1', title: 'T');

    expect(scheduler.ticks, isEmpty);
    expect(_rowOf(container), Availability.queued);
  });

  test('cada código estable tiene su propio mensaje', () {
    const List<ExternalDownloadErrorCode> stable = <ExternalDownloadErrorCode>[
      ExternalDownloadErrorCode.validationError,
      ExternalDownloadErrorCode.rateLimited,
      ExternalDownloadErrorCode.clickInFlight,
      ExternalDownloadErrorCode.dailyCapReached,
      ExternalDownloadErrorCode.tooManyActiveRequests,
      ExternalDownloadErrorCode.videoNotOfficial,
      ExternalDownloadErrorCode.videoNotAudio,
      ExternalDownloadErrorCode.videoDurationMissing,
      ExternalDownloadErrorCode.videoDetailsIncomplete,
      ExternalDownloadErrorCode.providerUnavailable,
      ExternalDownloadErrorCode.unavailable,
    ];
    expect(
      externalDownloadMessageFor(ExternalDownloadErrorCode.videoNotAudio),
      'Only the audio version of a song can be downloaded. This one is a '
      'music video.',
    );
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
    expect(
      third,
      isTrue,
      reason: 'ya no está en vuelo: el servidor es idempotente',
    );
    expect(repository.videoIds, <String>['vid-1', 'vid-1']);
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

  test('una petición que falla no para el sondeo vivo de la fila (R17-B3)',
      () async {
    final FakeExternalDownloadRepository repository =
        FakeExternalDownloadRepository(acceptedExternalDownload)
          ..pollResults = <ExternalDownloadPollResult>[jobInState('queued')];
    final _FakeScheduler scheduler = _FakeScheduler();
    final ProviderContainer container = _pollingContainer(
      repository,
      scheduler,
    );
    final ExternalDownloadController controller = container.read(
      externalDownloadControllerProvider.notifier,
    );
    await controller.request(videoId: 'vid-1', title: 'T');
    expect(scheduler.ticks, hasLength(1));

    repository.result = const ExternalDownloadFailure(
      ExternalDownloadErrorCode.dailyCapReached,
    );
    await controller.request(videoId: 'vid-1', title: 'T');

    expect(scheduler.cancelled, 0);
    await scheduler.pulse();
    expect(repository.polledJobIds, hasLength(1));
  });

  test('una petición correcta cambia el sondeo viejo por el del nuevo job',
      () async {
    final FakeExternalDownloadRepository repository =
        FakeExternalDownloadRepository(acceptedExternalDownload)
          ..pollResults = <ExternalDownloadPollResult>[jobInState('queued')];
    final _FakeScheduler scheduler = _FakeScheduler();
    final ProviderContainer container = _pollingContainer(
      repository,
      scheduler,
    );
    final ExternalDownloadController controller = container.read(
      externalDownloadControllerProvider.notifier,
    );
    await controller.request(videoId: 'vid-1', title: 'T');
    await controller.request(videoId: 'vid-1', title: 'T');

    expect(scheduler.ticks, hasLength(2));
    expect(scheduler.cancelled, 1);
  });

  test('el resultado de un sondeo del job viejo no pisa al job nuevo (A17-H1)',
      () async {
    final FakeExternalDownloadRepository repository =
        FakeExternalDownloadRepository(acceptedExternalDownload)
          ..pollResults = <ExternalDownloadPollResult>[jobInState('failed')]
          ..pollGate = Completer<void>();
    final _FakeScheduler scheduler = _FakeScheduler();
    final ProviderContainer container = _pollingContainer(
      repository,
      scheduler,
    );
    final ExternalDownloadController controller = container.read(
      externalDownloadControllerProvider.notifier,
    );
    await controller.request(videoId: 'vid-1', title: 'T');
    await scheduler.pulse();
    expect(repository.polledJobIds, hasLength(1));

    repository.result = const ExternalDownloadSuccess(
      RequestDownloadResponse(
        result: DownloadResult.accepted,
        download: DownloadInfoResponse(
          jobId: '223e4567-e89b-12d3-a456-426614174000',
          trackId: 'track-1',
          state: 'queued',
          bytesDone: null,
          bytesTotal: null,
          percent: null,
          speedBps: null,
          etaS: null,
        ),
      ),
    );
    await controller.request(videoId: 'vid-1', title: 'T');
    expect(scheduler.ticks, hasLength(2));
    expect(scheduler.cancelled, 1);

    repository.pollGate!.complete();
    await Future<void>.delayed(Duration.zero);

    expect(_rowOf(container), isNot(Availability.failed));
    expect(scheduler.cancelled, 1);
  });
}
