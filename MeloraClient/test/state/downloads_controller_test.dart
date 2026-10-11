// Pruebas de `DownloadsController` (bloque B3c): idempotencia,
// `downloadAll`, bulks solapados, cancelación, `retry`/`choosePick`,
// concurrencia y equidad de `D-82` §7.
//
// El planificador de ticks se sustituye siempre por uno que no dispara
// nada: el avance del progreso simulado se controla a mano llamando a
// `advanceSimulatedProgress()`, tal como exige `m0-client-architecture.md`.

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/domain/artwork.dart';
import 'package:melora_client/domain/download.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/state/catalog_controller.dart';
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/data/api/handshake_repository.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/downloads_controller.dart';

import '../support/fake_auth_repository.dart';
import '../support/fake_handshake_repository.dart';

void main() {
  late ProviderContainer container;

  setUp(() async {
    container = ProviderContainer(
      overrides: [
        downloadTickSchedulerProvider.overrideWithValue(
          (Duration interval, void Function() onTick) => () {},
        ),
        // Las reglas se prueban desde una lista vacía, no desde la semilla
        // del mock.
        initialDownloadRequestsProvider.overrideWithValue(
          const <DownloadRequest>[],
        ),
        handshakeRepositoryProvider.overrideWithValue(
          FakeHandshakeRepository(alwaysSucceedingHandshakeHandler),
        ),
        authRepositoryProvider.overrideWithValue(
          alwaysSucceedingAuthRepository(),
        ),
      ],
    );
    addTearDown(container.dispose);
    // El solicitante sale de la sesión iniciada, no de una constante.
    // `signIn` ya no acepta sesión sin `server` conectado (B1, revisión M3).
    await container
        .read(sessionControllerProvider.notifier)
        .connect('https://melora.test');
    await container
        .read(sessionControllerProvider.notifier)
        .signIn(
          username: 'joel',
          password: 'irrelevant-password',
          rememberDevice: false,
        );
  });

  DownloadsController controller() =>
      container.read(downloadsControllerProvider.notifier);

  DownloadsState state() => container.read(downloadsControllerProvider);

  CatalogController catalog() =>
      container.read(catalogControllerProvider.notifier);

  // Construye un `TrackListItem` mínimo, sin depender del catálogo mock,
  // para poder fabricar bulks sintéticos grandes sin 500 fixtures reales.
  TrackListItem fakeItem(String trackId, Availability availability) {
    return TrackListItem(
      track: Track(
        id: trackId,
        title: trackId,
        artistId: 'artist-fake',
        artistName: 'Fake Artist',
        albumId: 'album-fake',
        albumName: 'Fake Album',
        artworkId: 'art-fake',
        duration: const Duration(minutes: 3),
        isLiked: false,
        trackNumber: 1,
        isExplicit: false,
        variantKey: 'variant-$trackId',
      ),
      artwork: const Artwork(id: 'art-fake'),
      availability: availability,
      playbackState: PlaybackState.idle,
      duration: const Duration(minutes: 3),
      availableActions: const <TrackAction>[],
    );
  }

  group('Regla 1: idempotencia de requestDownload', () {
    test('llamarlo N veces no crea N solicitudes ni N trabajos', () {
      controller().requestDownload('track-thunder');
      controller().requestDownload('track-thunder');
      controller().requestDownload('track-thunder');

      expect(controller().requestsForTrack('track-thunder'), hasLength(1));
      expect(catalog().requestersOf('track-thunder'), <String>{'user-joel'});
    });

    test('pedir una pista que ya descarga otro usuario no crea un trabajo '
        'nuevo, y a partir de ahí sí se ve el progreso', () {
      // Fixture: track-fade-to-black ya está `downloading`, pedida solo
      // por marta.
      expect(
        catalog().globalAvailabilityOf('track-fade-to-black'),
        Availability.downloading,
      );
      expect(catalog().requestersOf('track-fade-to-black'), <String>{
        'user-marta',
      });

      controller().requestDownload('track-fade-to-black');

      // Sigue siendo el MISMO trabajo: sigue downloading, no se reinicia
      // a queued, y ahora tiene dos solicitantes.
      expect(
        catalog().globalAvailabilityOf('track-fade-to-black'),
        Availability.downloading,
      );
      expect(catalog().requestersOf('track-fade-to-black'), <String>{
        'user-marta',
        'user-joel',
      });

      final List<TrackListItem> items = catalog().buildTrackListItems(
        trackIds: const <String>['track-fade-to-black'],
        viewerUserId: 'user-joel',
        viewerPermissions: const <Permission>{},
        likedTrackIds: const <String>{},
      );
      expect(items.single.availability, Availability.downloading);
      expect(items.single.downloadProgress, isNotNull);
    });
  });

  group('Regla 2: downloadAll aplica la semántica exacta por estado', () {
    test('los siete estados mezclados se tratan como manda la regla, '
        'y no se reintenta la failed', () {
      final List<TrackListItem> items = <TrackListItem>[
        fakeItem('track-thunder', Availability.notAvailable),
        fakeItem('track-welcome', Availability.queued),
        fakeItem('track-rhapsody', Availability.failed),
        fakeItem('track-master-of-puppets', Availability.needsPick),
        fakeItem('track-stairway-to-heaven', Availability.downloading),
        fakeItem('track-fade-to-black', Availability.downloading),
        fakeItem('track-the-song-remains-the-same', Availability.matching),
        fakeItem('track-back-in-black', Availability.available),
      ];

      final BulkDownloadRequest bulk = controller().downloadAll(
        sourceListId: 'demo-mixed-states',
        sourceListTitle: 'Mixed states demo',
        items: items,
      );

      // available: nada que hacer, sin relación.
      expect(controller().requestsForTrack('track-back-in-black'), isEmpty);

      // needsPick / failed: se mantienen, SIN relación ni reintento.
      expect(controller().requestsForTrack('track-master-of-puppets'), isEmpty);
      expect(controller().requestsForTrack('track-rhapsody'), isEmpty);
      expect(
        catalog().globalAvailabilityOf('track-rhapsody'),
        Availability.failed,
      );
      expect(
        catalog().globalAvailabilityOf('track-master-of-puppets'),
        Availability.needsPick,
      );

      // notAvailable / queued / downloading / matching: se adjuntan.
      for (final String trackId in <String>[
        'track-thunder',
        'track-welcome',
        'track-stairway-to-heaven',
        'track-fade-to-black',
        'track-the-song-remains-the-same',
      ]) {
        expect(
          controller().requestsForTrack(trackId),
          hasLength(1),
          reason: trackId,
        );
      }
      expect(
        catalog().globalAvailabilityOf('track-thunder'),
        Availability.queued,
      );

      final BulkDownloadProgress progress = controller().bulkProgress(bulk.id);
      expect(progress.total, 8);
      expect(progress.failed, 1);
      expect(progress.needsPick, 1);
      expect(progress.available, 1);
    });

    test('downloadAll repetido sobre la misma lista es idempotente', () {
      final List<TrackListItem> items = <TrackListItem>[
        fakeItem('fake-1', Availability.notAvailable),
        fakeItem('fake-2', Availability.notAvailable),
      ];

      controller().downloadAll(
        sourceListId: 'album-x',
        sourceListTitle: 'Album X',
        items: items,
      );
      controller().downloadAll(
        sourceListId: 'album-x',
        sourceListTitle: 'Album X',
        items: items,
      );
      controller().downloadAll(
        sourceListId: 'album-x',
        sourceListTitle: 'Album X',
        items: items,
      );

      expect(controller().requestsForTrack('fake-1'), hasLength(1));
      expect(controller().requestsForTrack('fake-2'), hasLength(1));
      expect(state().bulks, hasLength(1));
    });
  });

  group('Regla 4: bulks solapados', () {
    test('un solo trabajo compartido, dos relaciones, prioridad efectiva '
        'derivada del mínimo', () {
      controller().downloadAll(
        sourceListId: 'album-a',
        sourceListTitle: 'Album A',
        items: <TrackListItem>[
          fakeItem('shared-track', Availability.notAvailable),
          fakeItem('other-a', Availability.notAvailable),
        ],
      );
      controller().downloadAll(
        sourceListId: 'playlist-b',
        sourceListTitle: 'Playlist B',
        items: <TrackListItem>[
          fakeItem('other-b-1', Availability.notAvailable),
          fakeItem('shared-track', Availability.notAvailable),
        ],
      );

      // Un solo trabajo global.
      expect(catalog().requestersOf('shared-track'), <String>{'user-joel'});
      // Dos relaciones (una por bulk).
      expect(controller().requestsForTrack('shared-track'), hasLength(2));

      // En album-a, shared-track está en posición 0 (mejor). En
      // playlist-b está en posición 1. La prioridad efectiva es el
      // mínimo: 0.
      expect(controller().effectivePriority('shared-track'), 0);
    });
  });

  group('Regla 5: lista grande != concurrencia grande', () {
    test('un bulk de 500 se acepta entero con pocas activas', () {
      final List<TrackListItem> items = <TrackListItem>[
        for (int i = 0; i < 500; i++)
          fakeItem('bulk-track-$i', Availability.notAvailable),
      ];

      final BulkDownloadRequest bulk = controller().downloadAll(
        sourceListId: 'huge-playlist',
        sourceListTitle: 'Huge playlist',
        items: items,
      );

      expect(bulk.orderedTrackIds, hasLength(500));
      expect(controller().bulkProgress(bulk.id).total, 500);
      expect(controller().bulkProgress(bulk.id).queued, 500);

      controller().advanceSimulatedProgress();

      final BulkDownloadProgress progress = controller().bulkProgress(bulk.id);
      expect(progress.downloading, maxConcurrentActiveDownloads);
      expect(progress.queued, 500 - maxConcurrentActiveDownloads);
    });
  });

  group('Regla 6: cancelBulk', () {
    test('no cancela el interés global si el usuario sigue queriendo la '
        'pista desde otro bulk activo', () {
      controller().downloadAll(
        sourceListId: 'album-a',
        sourceListTitle: 'Album A',
        items: <TrackListItem>[
          fakeItem('shared-track', Availability.notAvailable),
        ],
      );
      final BulkDownloadRequest bulkB = controller().downloadAll(
        sourceListId: 'playlist-b',
        sourceListTitle: 'Playlist B',
        items: <TrackListItem>[
          fakeItem('shared-track', Availability.notAvailable),
        ],
      );

      controller().cancelBulk(bulkB.id);

      // La relación de playlist-b desaparece...
      expect(
        state().requests.where((DownloadRequest r) => r.bulkId == bulkB.id),
        isEmpty,
      );
      // ...pero la de album-a sigue viva, y el interés global del usuario
      // NO se cancela.
      expect(controller().requestsForTrack('shared-track'), hasLength(1));
      expect(catalog().requestersOf('shared-track'), <String>{'user-joel'});
      expect(
        catalog().globalAvailabilityOf('shared-track'),
        isNot(Availability.notAvailable),
      );
    });

    test('cancela de verdad cuando no queda ninguna otra relación', () {
      final BulkDownloadRequest bulk = controller().downloadAll(
        sourceListId: 'album-solo',
        sourceListTitle: 'Album Solo',
        items: <TrackListItem>[
          fakeItem('solo-track', Availability.notAvailable),
        ],
      );

      controller().cancelBulk(bulk.id);

      expect(controller().requestsForTrack('solo-track'), isEmpty);
      expect(
        catalog().globalAvailabilityOf('solo-track'),
        Availability.notAvailable,
      );
      expect(controller().bulkProgress(bulk.id).cancelled, 1);
    });
  });

  group('Regla 7: cancelRequest', () {
    test('con otro solicitante deja el trabajo vivo', () {
      // track-fade-to-black: global downloading, solicitada por marta.
      controller().requestDownload('track-fade-to-black');
      expect(catalog().requestersOf('track-fade-to-black'), <String>{
        'user-marta',
        'user-joel',
      });

      controller().cancelRequest('track-fade-to-black');

      expect(controller().requestsForTrack('track-fade-to-black'), isEmpty);
      expect(catalog().requestersOf('track-fade-to-black'), <String>{
        'user-marta',
      });
      expect(
        catalog().globalAvailabilityOf('track-fade-to-black'),
        Availability.downloading,
      );
    });

    test('sin otros solicitantes, el trabajo se cancela y vuelve a '
        'notAvailable', () {
      controller().requestDownload('track-thunder');
      controller().cancelRequest('track-thunder');

      expect(controller().requestsForTrack('track-thunder'), isEmpty);
      expect(
        catalog().globalAvailabilityOf('track-thunder'),
        Availability.notAvailable,
      );
    });
  });

  group('Regla 9: failed != needsPick', () {
    test('retry sobre needsPick no hace nada', () {
      final DownloadActionResult result = controller().retry(
        'track-master-of-puppets',
      );

      expect(result, DownloadActionResult.invalidState);
      expect(
        catalog().globalAvailabilityOf('track-master-of-puppets'),
        Availability.needsPick,
      );
      expect(controller().requestsForTrack('track-master-of-puppets'), isEmpty);
    });

    test('choosePick sobre failed no hace nada', () {
      final DownloadActionResult result = controller().choosePick(
        'track-rhapsody',
        'candidate-mop-1',
      );

      expect(result, DownloadActionResult.invalidState);
      expect(
        catalog().globalAvailabilityOf('track-rhapsody'),
        Availability.failed,
      );
      expect(controller().requestsForTrack('track-rhapsody'), isEmpty);
    });

    test(
      'retry sobre failed lo pone en queued y crea una relación directa',
      () {
        final DownloadActionResult result = controller().retry(
          'track-rhapsody',
        );

        expect(result, DownloadActionResult.ok);
        expect(
          catalog().globalAvailabilityOf('track-rhapsody'),
          Availability.queued,
        );
        expect(controller().requestsForTrack('track-rhapsody'), hasLength(1));
      },
    );

    test('choosePick sobre needsPick con un candidato inexistente devuelve '
        'error explícito y no cambia nada', () {
      final DownloadActionResult result = controller().choosePick(
        'track-master-of-puppets',
        'candidate-inexistente',
      );

      expect(result, DownloadActionResult.unknownCandidate);
      expect(
        catalog().globalAvailabilityOf('track-master-of-puppets'),
        Availability.needsPick,
      );
    });

    test(
      'choosePick sobre needsPick con un candidato válido pasa a queued',
      () {
        final DownloadActionResult result = controller().choosePick(
          'track-master-of-puppets',
          'candidate-mop-1',
        );

        expect(result, DownloadActionResult.ok);
        expect(
          catalog().globalAvailabilityOf('track-master-of-puppets'),
          Availability.queued,
        );
        expect(
          controller().requestsForTrack('track-master-of-puppets'),
          hasLength(1),
        );
      },
    );
  });

  group('Regla 11: needsPick y failed no bloquean al resto del bulk', () {
    test('las demás pistas siguen avanzando aunque haya needsPick/failed', () {
      final BulkDownloadRequest bulk = controller().downloadAll(
        sourceListId: 'mixed-progress',
        sourceListTitle: 'Mixed progress',
        items: <TrackListItem>[
          fakeItem('progressing-1', Availability.notAvailable),
          fakeItem('track-master-of-puppets', Availability.needsPick),
          fakeItem('track-rhapsody', Availability.failed),
        ],
      );

      // Tick 1 solo promueve `progressing-1` de `queued` a `downloading`
      // (percent: 0); cada tick siguiente avanza un 25 %, así que hacen
      // falta 4 ticks más (5 en total) para llegar al 100 % y completar.
      for (int i = 0; i < 5; i++) {
        controller().advanceSimulatedProgress();
      }

      final BulkDownloadProgress progress = controller().bulkProgress(bulk.id);
      expect(progress.available, 1); // progressing-1 completó su descarga.
      expect(progress.needsPick, 1);
      expect(progress.failed, 1);
    });
  });

  group('Regla 12: equidad entre bulks', () {
    test('con dos bulks activos, ambos avanzan', () {
      final BulkDownloadRequest bulkA = controller().downloadAll(
        sourceListId: 'fair-a',
        sourceListTitle: 'Fair A',
        items: <TrackListItem>[
          for (int i = 0; i < 5; i++)
            fakeItem('fair-a-$i', Availability.notAvailable),
        ],
      );
      final BulkDownloadRequest bulkB = controller().downloadAll(
        sourceListId: 'fair-b',
        sourceListTitle: 'Fair B',
        items: <TrackListItem>[
          for (int i = 0; i < 5; i++)
            fakeItem('fair-b-$i', Availability.notAvailable),
        ],
      );

      controller().advanceSimulatedProgress();

      final BulkDownloadProgress progressA = controller().bulkProgress(
        bulkA.id,
      );
      final BulkDownloadProgress progressB = controller().bulkProgress(
        bulkB.id,
      );

      // Ninguno de los dos bulks se queda en 0: el hueco de concurrencia
      // se ha repartido entre ambos, no agotado en el primero.
      expect(progressA.downloading, greaterThan(0));
      expect(progressB.downloading, greaterThan(0));
    });
  });

  test('el pulso de progreso se para al desecharse el controlador', () {
    // Sin esto, el `Timer.periodic` real seguiría latiendo tras cada hot
    // restart y llamaría a `advanceSimulatedProgress` sobre un `Notifier`
    // ya desechado.
    bool cancelled = false;
    final ProviderContainer isolated = ProviderContainer(
      overrides: [
        downloadTickSchedulerProvider.overrideWithValue(
          (Duration interval, void Function() onTick) => () {
            cancelled = true;
          },
        ),
        initialDownloadRequestsProvider.overrideWithValue(
          const <DownloadRequest>[],
        ),
      ],
    );
    isolated.read(downloadsControllerProvider);
    expect(cancelled, isFalse);

    isolated.dispose();
    expect(cancelled, isTrue);
  });
}
