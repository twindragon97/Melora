// Download de playlist frente a la sesión (re-auditoría de M9): una respuesta
// de Download de la sesión anterior no se pinta en la siguiente.

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/playlists_repository.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/state/playlists_controller.dart';
import 'package:melora_client/state/session_controller.dart';

import '../support/fake_signed_in_session.dart';
import '../support/playlist_download_fakes.dart';

const String _id = 'pl-1';

void main() {
  late PlaylistWithDuplicateServer server;
  late ProviderContainer container;
  late PlaylistsController controller;

  FakeSignedInSession session() =>
      container.read(sessionControllerProvider.notifier) as FakeSignedInSession;

  setUp(() async {
    FakeSignedInSession.userId = 'user-a';
    server = PlaylistWithDuplicateServer();
    container = ProviderContainer(
      overrides: [
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        playlistsRepositoryProvider.overrideWithValue(server),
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

  test('un Download de la sesión anterior no se pinta en los detalles de la '
      'siguiente', () async {
    final int generationWhenPressed = controller.sessionGeneration;

    await switchToUserB();
    await controller.openDetail(_id);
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
  });

}
