// Sondeo y Download de playlist frente a la sesión y al borrado ajeno
// (re-auditoría de M9): el objetivo de sondeo no sobrevive a un cambio de
// sesión, una respuesta de Download de la sesión anterior no se pinta en la
// siguiente, y un 404 corta el sondeo.

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/playlists_repository.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/state/playlists_controller.dart';
import 'package:melora_client/state/server_catalog_controller.dart';
import 'package:melora_client/state/session_controller.dart';

import '../support/fake_signed_in_session.dart';
import '../support/playlist_download_fakes.dart';

const String _id = 'pl-1';

void main() {
  late PlaylistWithDuplicateServer server;
  late ManualPollScheduler scheduler;
  late ProviderContainer container;
  late PlaylistsController controller;

  FakeSignedInSession session() =>
      container.read(sessionControllerProvider.notifier) as FakeSignedInSession;

  setUp(() async {
    FakeSignedInSession.userId = 'user-a';
    server = PlaylistWithDuplicateServer();
    scheduler = ManualPollScheduler();
    container = ProviderContainer(
      overrides: [
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        playlistsRepositoryProvider.overrideWithValue(server),
        albumPollSchedulerProvider.overrideWithValue(scheduler.call),
      ],
    );
    addTearDown(container.dispose);
    controller = container.read(playlistsControllerProvider.notifier);
    await pumpEventQueue();
    await controller.openDetail(_id);
    server.detailReads = 0;
  });

  Future<void> switchToUserB() async {
    session().signInAs(null);
    await pumpEventQueue();
    session().signInAs('user-b');
    await pumpEventQueue();
  }

  test('el objetivo de sondeo y la pausa no sobreviven al cambio de sesión: '
      'al reanudar no se pide la playlist del usuario anterior', () async {
    controller.setPollingTarget(_id);
    controller.pausePolling();

    await switchToUserB();
    server.detailReads = 0;
    controller.resumePolling();
    await pumpEventQueue();

    expect(controller.polledPlaylistId, isNull);
    expect(server.detailReads, 0);
  });

  test('un Download de la sesión anterior no se pinta en los detalles de la '
      'siguiente', () async {
    final int generationWhenPressed = controller.sessionGeneration;

    await switchToUserB();
    await controller.openDetail(_id);
    controller.setPollingTarget(_id);
    controller.applyDownloadResult(
      't1',
      queuedDownloadResponse,
      sessionGeneration: generationWhenPressed,
    );

    final List<Availability> rows = <Availability>[
      for (final PlaylistEntry entry
          in container
              .read(playlistsControllerProvider)
              .details[_id]!
              .detail!
              .items)
        entry.row.availability,
    ];
    expect(rows, everyElement(Availability.notAvailable));
    expect(scheduler.scheduled, isEmpty);
  });

  test(
    'un 404 en el sondeo lo corta: no hay backoff ni más peticiones',
    () async {
      controller.setPollingTarget(_id);
      controller.applyDownloadResult(
        't1',
        queuedDownloadResponse,
        sessionGeneration: controller.sessionGeneration,
      );
      expect(scheduler.scheduled, hasLength(1));

      server.failNextGet = PlaylistsErrorCode.notFound;
      scheduler.fireLast();
      await pumpEventQueue();
      expect(server.detailReads, 1);
      expect(
        scheduler.scheduled,
        hasLength(1),
        reason: 'borrada en otro dispositivo: no se reprograma',
      );

      scheduler.fireAll();
      await pumpEventQueue();
      expect(server.detailReads, 1);
    },
  );
}
