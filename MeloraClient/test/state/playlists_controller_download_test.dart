// Download dentro de una playlist (defecto del owner, prueba de M9): la fila se
// quedaba en su primer estado hasta salir y volver a entrar, porque el pulso
// inmediato y el sondeo de D-161 sólo existían para la página de álbum.
//
// Fija: el pulso toca todas las entradas de la pista (D-175) y sube la época
// de escrituras; el sondeo de la playlist abierta se arma sólo con filas
// vivas, nunca deja más de un tick útil, y callado no hace red.

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/playlists_repository.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/state/playlists_controller.dart';
import 'package:melora_client/state/server_catalog_controller.dart';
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
  late ManualPollScheduler scheduler;
  late ProviderContainer container;
  late PlaylistsController controller;

  setUp(() async {
    server = PlaylistWithDuplicateServer();
    scheduler = ManualPollScheduler();
    container = ProviderContainer(
      overrides: [
        sessionControllerProvider.overrideWith(_AuthenticatedSession.new),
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

  test('(c) con filas vivas se programa un tick y el sondeo refresca hasta '
      '`available`; entonces no se programa más', () async {
    controller.setPollingTarget(_id);
    expect(scheduler.scheduled, isEmpty, reason: 'sin filas vivas no hay tick');

    controller.applyDownloadResult(
      't1',
      queuedDownloadResponse,
      sessionGeneration: controller.sessionGeneration,
    );
    expect(scheduler.scheduled, hasLength(1));
    expect(scheduler.scheduled.last.delay, kLivePollInterval);

    server.availabilityOf['t1'] = Availability.downloading;
    scheduler.fireLast();
    await pumpEventQueue();
    expect(server.detailReads, 1);
    expect(rows().first, Availability.downloading);
    expect(scheduler.scheduled, hasLength(2));
    expect(scheduler.scheduled.last.delay, kLivePollInterval);

    server.availabilityOf['t1'] = Availability.available;
    scheduler.fireLast();
    await pumpEventQueue();
    expect(server.detailReads, 2);
    expect(rows(), <Availability>[
      Availability.available,
      Availability.notAvailable,
      Availability.available,
    ]);
    expect(scheduler.scheduled, hasLength(2), reason: 'ya no hay filas vivas');
  });

  test('(c2) con la fila descargándose el sondeo se queda en 2 s, tick tras '
      'tick (D-222)', () async {
    controller.setPollingTarget(_id);
    controller.applyDownloadResult(
      't1',
      queuedDownloadResponse,
      sessionGeneration: controller.sessionGeneration,
    );
    server.availabilityOf['t1'] = Availability.downloading;
    scheduler.fireLast();
    await pumpEventQueue();
    for (int tick = 0; tick < 6; tick++) {
      expect(scheduler.scheduled.last.delay, kLivePollInterval);
      scheduler.fireLast();
      await pumpEventQueue();
    }
    expect(scheduler.scheduled.last.delay, kLivePollInterval);
  });

  test('(c4) una petición sin job se sondea despacio desde el primer tick', () {
    controller.setPollingTarget(_id);
    controller.applyDownloadResult(
      't1',
      queuedWithoutJobResponse,
      sessionGeneration: controller.sessionGeneration,
    );
    expect(scheduler.scheduled.last.delay, kAlbumPollInterval);
  });

  test('(c3) una fila que sigue en cola se sondea despacio, no cada 2 s para '
      'siempre', () async {
    controller.setPollingTarget(_id);
    controller.applyDownloadResult(
      't1',
      queuedDownloadResponse,
      sessionGeneration: controller.sessionGeneration,
    );
    // Recién pedida, con job: 2 s hasta la primera lectura.
    expect(scheduler.scheduled.last.delay, kLivePollInterval);
    server.availabilityOf['t1'] = Availability.queued;
    scheduler.fireLast();
    await pumpEventQueue();
    for (int tick = 0; tick < 6; tick++) {
      expect(scheduler.scheduled.last.delay, kAlbumPollInterval);
      scheduler.fireLast();
      await pumpEventQueue();
    }
    expect(scheduler.scheduled.last.delay, kAlbumPollInterval);
  });

  test('(c) los ticks viejos no hacen red: sólo cuenta el último', () async {
    controller.setPollingTarget(_id);
    controller.applyDownloadResult(
      't1',
      queuedDownloadResponse,
      sessionGeneration: controller.sessionGeneration,
    );
    server.availabilityOf['t1'] = Availability.downloading;
    // Un segundo Download invalida el tick anterior (nunca más de uno vivo).
    controller.applyDownloadResult(
      't1',
      queuedDownloadResponse,
      sessionGeneration: controller.sessionGeneration,
    );
    expect(scheduler.scheduled, hasLength(2));

    scheduler.fireAll();
    await pumpEventQueue();

    expect(server.detailReads, 1);
  });

  test('(d) sin filas vivas no hay tick', () async {
    controller.setPollingTarget(_id);
    await controller.openDetail(_id);

    expect(scheduler.scheduled, isEmpty);
  });

  test('(e) salir de la pantalla: los ticks pendientes no hacen red', () async {
    controller.setPollingTarget(_id);
    controller.applyDownloadResult(
      't1',
      queuedDownloadResponse,
      sessionGeneration: controller.sessionGeneration,
    );
    expect(scheduler.scheduled, hasLength(1));

    controller.setPollingTarget(null);
    scheduler.fireAll();
    await pumpEventQueue();

    expect(server.detailReads, 0);
  });

  test('(e) pausar la app: los ticks pendientes no hacen red, y al reanudar '
      'se vuelve a pedir', () async {
    controller.setPollingTarget(_id);
    controller.applyDownloadResult(
      't1',
      queuedDownloadResponse,
      sessionGeneration: controller.sessionGeneration,
    );

    controller.pausePolling();
    scheduler.fireAll();
    await pumpEventQueue();
    expect(server.detailReads, 0);

    server.availabilityOf['t1'] = Availability.downloading;
    controller.resumePolling();
    await pumpEventQueue();
    expect(server.detailReads, 1);
    expect(rows().first, Availability.downloading);
    expect(scheduler.scheduled.last.delay, kLivePollInterval);
  });

  test('un fallo del sondeo no tira la pantalla y se reintenta con espera '
      'creciente', () async {
    controller.setPollingTarget(_id);
    controller.applyDownloadResult(
      't1',
      queuedDownloadResponse,
      sessionGeneration: controller.sessionGeneration,
    );

    server.failNextGet = PlaylistsErrorCode.network;
    scheduler.fireLast();
    await pumpEventQueue();

    final PlaylistDetailState loaded = container
        .read(playlistsControllerProvider)
        .details[_id]!;
    expect(loaded.detail, isNotNull);
    expect(rows().first, Availability.queued);
    expect(scheduler.scheduled.last.delay, kAlbumPollInterval);
  });
}
