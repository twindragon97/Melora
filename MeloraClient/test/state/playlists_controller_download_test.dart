// Download dentro de una playlist (defecto del owner, prueba de M9): la fila se
// quedaba en su primer estado hasta salir y volver a entrar.
//
// Fija: el pulso toca todas las entradas de la pista (D-175) y sube la época
// de escrituras. El curso posterior de la descarga lo superpone el almacén del
// canal (M19 C8a): `test/widget/list_store_overlay_test.dart`.

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/playlists_repository.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/state/playlists_controller.dart';
import 'package:melora_client/state/session_controller.dart';

import '../support/playlist_download_fakes.dart';

const String _id = 'pl-1';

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

void main() {
  late PlaylistWithDuplicateServer server;
  late ProviderContainer container;
  late PlaylistsController controller;

  setUp(() async {
    server = PlaylistWithDuplicateServer();
    container = ProviderContainer(
      overrides: [
        sessionControllerProvider.overrideWith(_AuthenticatedSession.new),
        playlistsRepositoryProvider.overrideWithValue(server),
      ],
    );
    addTearDown(container.dispose);
    controller = container.read(playlistsControllerProvider.notifier);
    await pumpEventQueue();
    await controller.openDetail(_id);
    server.detailReads = 0;
  });

  List<Availability> rows() => <Availability>[
    for (final PlaylistEntry entry
        in container
            .read(playlistsControllerProvider)
            .details[_id]!
            .detail!
            .items)
      entry.row.availability,
  ];

  test('(a) Download de una pista que está dos veces cambia las dos filas al '
      'momento', () {
    controller.applyDownloadResult(
      't1',
      queuedDownloadResponse,
      sessionGeneration: controller.sessionGeneration,
    );

    expect(rows(), <Availability>[
      Availability.queued,
      Availability.notAvailable,
      Availability.queued,
    ]);
  });

  test('(a) la fila no hereda acciones que el servidor no sirve', () {
    controller.applyDownloadResult(
      't1',
      queuedDownloadResponse,
      sessionGeneration: controller.sessionGeneration,
    );

    final PlaylistEntry first = container
        .read(playlistsControllerProvider)
        .details[_id]!
        .detail!
        .items
        .first;
    expect(first.row.availableActions, <TrackAction>[
      TrackAction.cancelDownload,
    ]);
    expect(first.row.downloadProgress, isNull);
  });

  test('(a) la fila conserva el like que el servidor anunció tras '
      'Download', () async {
    server.rowActions = <TrackAction>[TrackAction.like];
    await controller.openDetail(_id);

    controller.applyDownloadResult(
      't1',
      queuedDownloadResponse,
      sessionGeneration: controller.sessionGeneration,
    );

    final PlaylistEntry first = container
        .read(playlistsControllerProvider)
        .details[_id]!
        .detail!
        .items
        .first;
    expect(first.row.availableActions, <TrackAction>[
      TrackAction.like,
      TrackAction.cancelDownload,
    ]);
  });

  test('(a) una fila ya likeada conserva unlike tras Download (el servidor '
      'anuncia un único like para los dos sentidos)', () async {
    server.rowActions = <TrackAction>[TrackAction.like];
    server.rowsAreLiked = true;
    await controller.openDetail(_id);

    controller.applyDownloadResult(
      't1',
      queuedDownloadResponse,
      sessionGeneration: controller.sessionGeneration,
    );

    final PlaylistEntry first = container
        .read(playlistsControllerProvider)
        .details[_id]!
        .detail!
        .items
        .first;
    expect(first.row.availableActions, <TrackAction>[
      TrackAction.unlike,
      TrackAction.cancelDownload,
    ]);
  });

  test('(b) un GET enviado antes del Download y respondido después no revierte '
      'la fila', () async {
    final Completer<void> gate = Completer<void>();
    server.holdGet = gate;
    final Future<void> inFlight = controller.openDetail(_id);
    await pumpEventQueue();
    expect(server.detailReads, 1, reason: 'el GET ya salió con notAvailable');

    controller.applyDownloadResult(
      't1',
      queuedDownloadResponse,
      sessionGeneration: controller.sessionGeneration,
    );
    gate.complete();
    await inFlight;

    expect(rows(), <Availability>[
      Availability.queued,
      Availability.notAvailable,
      Availability.queued,
    ]);
  });
}
