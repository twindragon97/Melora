// "Download all" solo aparece si tiene algo que hacer (petición del owner,
// 2026-09-22): con todo en el servidor se oculta.

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/mock/mock_permissions.dart';
import 'package:melora_client/features/detail/detail_scaffold.dart';
import 'package:melora_client/state/catalog_controller.dart';

void main() {
  late ProviderContainer container;

  setUp(() {
    container = ProviderContainer();
    addTearDown(container.dispose);
  });

  TrackList listOf(List<String> trackIds) => container
      .read(catalogControllerProvider.notifier)
      .buildTrackList(
        id: 'demo',
        kind: TrackListKind.playlist,
        title: 'Demo',
        trackIds: trackIds,
        viewerUserId: 'user-joel',
        viewerPermissions: mockRolePermissions[Role.listener]!,
        likedTrackIds: const <String>{},
      );

  test('todo disponible: no hay nada que descargar', () {
    expect(
      hasSomethingToDownload(listOf(<String>['track-back-in-black'])),
      isFalse,
    );
  });

  test(
    'solo fallidas o pendientes de elección: tampoco (exigen su acción)',
    () {
      expect(
        hasSomethingToDownload(
          listOf(<String>['track-rhapsody', 'track-master-of-puppets']),
        ),
        isFalse,
      );
    },
  );

  test('alguna fuera del servidor o de camino: sí', () {
    expect(
      hasSomethingToDownload(
        listOf(<String>['track-back-in-black', 'track-thunder']),
      ),
      isTrue,
    );
    expect(
      hasSomethingToDownload(
        listOf(<String>['track-back-in-black', 'track-welcome']),
      ),
      isTrue,
    );
  });
}
