// M10 C2: `LibrarySavesController` contra el doble en memoria del repositorio.
// Fija las reglas de `m10-saves.md` §2.5: superposición optimista, vuelta atrás
// sólo del cambio fallido, escritura en vuelo que gana a la relectura, cola por
// entidad y estado vacío al cerrar sesión.

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/state/library_saves_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_library_saves_repository.dart';
import '../support/fake_signed_in_session.dart';

void main() {
  late FakeLibrarySavesRepository server;
  late ProviderContainer container;

  LibrarySavesController controller() =>
      container.read(librarySavesControllerProvider.notifier);
  LibrarySavesState state() => container.read(librarySavesControllerProvider);
  String? toast() => container.read(toastControllerProvider).message;
  FakeSignedInSession session() =>
      container.read(sessionControllerProvider.notifier) as FakeSignedInSession;

  Future<void> start({
    Set<String> liked = const <String>{},
    Set<String> albums = const <String>{},
    Set<String> artists = const <String>{},
  }) async {
    FakeSignedInSession.userId = 'user-a';
    server = FakeLibrarySavesRepository(
      likedTrackIds: liked,
      savedAlbumIds: albums,
      followedArtistIds: artists,
    );
    container = ProviderContainer(
      overrides: [
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        librarySavesRepositoryProvider.overrideWithValue(server),
        toastSchedulerProvider.overrideWithValue((_, _) {}),
      ],
    );
    addTearDown(container.dispose);
    container.listen(librarySavesControllerProvider, (_, _) {});
    await pumpEventQueue();
    server.calls.clear();
  }

  group('resumen', () {
    test('se carga al autenticarse', () async {
      await start(liked: <String>{'t-1', 't-2'}, albums: <String>{'al-1'});

      expect(state().summary!.likedTracks, 2);
      expect(state().summary!.savedAlbums, 1);
      expect(state().summary!.followedArtists, 0);
    });

    test('un fallo del resumen conserva lo cargado y anota el error', () async {
      await start(liked: <String>{'t-1'});

      server.failWith = LibrarySavesErrorCode.network;
      await controller().reloadSummary();

      expect(state().summary!.likedTracks, 1);
      expect(state().summaryError, LibrarySavesErrorCode.network);
    });
  });

  group('escritura optimista', () {
    test('like cambia el override y el contador al momento', () async {
      await start();
      server.writeGate = Completer<void>().future;

      unawaited(controller().like('t-1'));

      expect(state().likedOverrides['t-1'], isTrue);
      expect(state().summary!.likedTracks, 1);
    });

    test('like que sale bien lo deja puesto y no avisa', () async {
      await start();

      final LibrarySavesErrorCode? failure = await controller().like('t-1');
      await pumpEventQueue();

      expect(failure, isNull);
      expect(state().likedOverrides['t-1'], isTrue);
      expect(server.likedTrackIds, contains('t-1'));
      expect(state().summary!.likedTracks, 1);
      expect(toast(), isNull);
    });

    test('like con fallo del servidor restaura false y avisa', () async {
      await start();
      server.failWith = LibrarySavesErrorCode.rateLimited;

      final LibrarySavesErrorCode? failure = await controller().like('t-1');
      await pumpEventQueue();

      expect(failure, LibrarySavesErrorCode.rateLimited);
      expect(state().likedOverrides.containsKey('t-1'), isFalse);
      expect(state().summary!.likedTracks, 0);
      expect(toast(), "Couldn't update your library. Try again.");
    });

    test('guardar album externo: tope diario revierte y dice el motivo', () async {
      await start();
      server.failWith = LibrarySavesErrorCode.importCapReached;

      final LibrarySavesErrorCode? failure = await controller()
          .saveExternalAlbum('MPREb_1');
      await pumpEventQueue();

      expect(failure, LibrarySavesErrorCode.importCapReached);
      expect(state().savedExternalAlbumOverrides.containsKey('MPREb_1'), false);
      expect(toast(), "You've reached today's limit for adding albums.");
    });

    test('guardar album externo: no importable revierte y dice el motivo', () async {
      await start();
      server.failWith = LibrarySavesErrorCode.notImportable;

      final LibrarySavesErrorCode? failure = await controller()
          .saveExternalAlbum('MPREb_1');
      await pumpEventQueue();

      expect(failure, LibrarySavesErrorCode.notImportable);
      expect(state().savedExternalAlbumOverrides.containsKey('MPREb_1'), false);
      expect(toast(), "This album can't be added.");
    });

    test('el fallo vuelve a lo último que el servidor confirmó', () async {
      await start();
      await controller().like('t-1');
      server.failWith = LibrarySavesErrorCode.network;

      await controller().unlike('t-1');
      await pumpEventQueue();

      expect(state().likedOverrides['t-1'], isTrue);
      expect(toast(), AppStrings.libraryUpdateFailed);
    });

    test('vuelta atrás sólo del cambio fallido: las demás entidades se '
        'quedan', () async {
      await start();
      await controller().like('t-1');
      await controller().saveAlbum('al-1');
      server.failWith = LibrarySavesErrorCode.network;

      await controller().followArtist('a-1');
      await pumpEventQueue();

      expect(state().likedOverrides['t-1'], isTrue);
      expect(state().savedAlbumOverrides['al-1'], isTrue);
      expect(state().followedArtistOverrides.containsKey('a-1'), isFalse);
      expect(state().summary!.likedTracks, 1);
      expect(state().summary!.savedAlbums, 1);
      expect(state().summary!.followedArtists, 0);
      expect(toast(), AppStrings.libraryUpdateFailed);
    });

    test('álbum y artista: dar y quitar, con su contador', () async {
      await start();

      await controller().saveAlbum('al-1');
      await controller().followArtist('a-1');
      await pumpEventQueue();
      expect(server.savedAlbumIds, contains('al-1'));
      expect(server.followedArtistIds, contains('a-1'));
      expect(state().summary!.savedAlbums, 1);
      expect(state().summary!.followedArtists, 1);

      await controller().unsaveAlbum('al-1');
      await controller().unfollowArtist('a-1');
      await pumpEventQueue();
      expect(state().savedAlbumOverrides['al-1'], isFalse);
      expect(state().followedArtistOverrides['a-1'], isFalse);
      expect(state().summary!.savedAlbums, 0);
      expect(state().summary!.followedArtists, 0);
    });

    test('el contador no baja de cero', () async {
      await start();
      server.writeGate = Completer<void>().future;

      unawaited(controller().unlike('t-1'));

      expect(state().summary!.likedTracks, 0);
    });
  });

  group('escritura en vuelo contra relectura', () {
    test('un resumen pedido con la escritura en vuelo no la pisa', () async {
      await start();
      final Completer<void> gate = Completer<void>();
      server.writeGate = gate.future;

      final Future<LibrarySavesErrorCode?> write = controller().like('t-1');
      // El servidor aún no ha aplicado el like: este resumen sale con 0.
      await controller().reloadSummary();

      expect(state().summary!.likedTracks, 1);

      gate.complete();
      await write;
      await pumpEventQueue();
      expect(state().summary!.likedTracks, 1);
    });

    test('un resumen enviado antes de la escritura y respondido después '
        'tampoco', () async {
      await start();
      final Completer<void> hold = Completer<void>();
      server.holdNextRead = hold;
      final Future<void> staleReload = controller().reloadSummary();
      await pumpEventQueue();

      await controller().like('t-1');
      await pumpEventQueue();
      expect(state().summary!.likedTracks, 1);

      hold.complete();
      await staleReload;

      expect(state().summary!.likedTracks, 1);
    });

    test(
      'al vaciarse la cola se relee el resumen y corrige el ajuste',
      () async {
        await start(liked: <String>{'t-1'});
        // La fila decía "no likeada" pero el servidor ya la tenía: el ajuste
        // optimista sube a 2 y la relectura lo deja en 1.
        await controller().like('t-1');
        await pumpEventQueue();

        expect(state().summary!.likedTracks, 1);
        expect(server.calls.where((String c) => c == 'summary'), isNotEmpty);
      },
    );

    test('contains enviado antes de un toque no pisa el override', () async {
      await start();
      final Completer<void> hold = Completer<void>();
      server.holdNextRead = hold;
      final Future<void> staleCheck = controller().refreshLiked(<String>[
        't-1',
      ]);
      await pumpEventQueue();

      await controller().like('t-1');
      hold.complete();
      await staleCheck;

      // La respuesta vieja decía false.
      expect(state().likedOverrides['t-1'], isTrue);
    });

    test(
      'contains adopta lo que dice el servidor y sólo de lo pedido',
      () async {
        await start(liked: <String>{'t-1', 't-9'});

        await controller().refreshLiked(<String>['t-1', 't-2']);

        expect(state().likedOverrides, <String, bool>{
          't-1': true,
          't-2': false,
        });
      },
    );
  });

  group('cola por entidad', () {
    test('dos toques rápidos like/unlike salen en orden y acaban en el '
        'último', () async {
      await start();
      final Completer<void> gate = Completer<void>();
      server.writeGate = gate.future;

      final Future<LibrarySavesErrorCode?> first = controller().like('t-1');
      final Future<LibrarySavesErrorCode?> second = controller().unlike('t-1');
      await pumpEventQueue();

      // El DELETE no adelanta al PUT.
      expect(server.calls, <String>['likeTrack:t-1']);
      expect(state().likedOverrides['t-1'], isFalse);

      gate.complete();
      expect(await first, isNull);
      expect(await second, isNull);
      await pumpEventQueue();

      expect(server.calls.where((String c) => c.contains('Track:')), <String>[
        'likeTrack:t-1',
        'unlikeTrack:t-1',
      ]);
      expect(server.likedTrackIds, isEmpty);
      expect(state().likedOverrides['t-1'], isFalse);
      expect(state().summary!.likedTracks, 0);
      expect(toast(), isNull);
    });

    test('un fallo con otra escritura detrás no revierte ni avisa: manda '
        'la última', () async {
      await start();
      server.scriptedWriteOutcomes.addAll(<LibrarySavesErrorCode?>[
        LibrarySavesErrorCode.network,
        null,
      ]);
      final Completer<void> gate = Completer<void>();
      server.writeGate = gate.future;

      final Future<LibrarySavesErrorCode?> first = controller().like('t-1');
      final Future<LibrarySavesErrorCode?> second = controller().unlike('t-1');
      gate.complete();

      expect(await first, LibrarySavesErrorCode.network);
      expect(await second, isNull);
      await pumpEventQueue();

      expect(state().likedOverrides['t-1'], isFalse);
      expect(state().summary!.likedTracks, 0);
      expect(toast(), isNull);
    });

    test('si fallan las dos, vuelve a lo confirmado y avisa una vez', () async {
      await start();
      server.failWith = LibrarySavesErrorCode.network;
      final Completer<void> gate = Completer<void>();
      server.writeGate = gate.future;

      final Future<LibrarySavesErrorCode?> first = controller().like('t-1');
      final Future<LibrarySavesErrorCode?> second = controller().unlike('t-1');
      gate.complete();
      await first;
      await second;
      await pumpEventQueue();

      expect(state().likedOverrides.containsKey('t-1'), isFalse);
      expect(state().summary!.likedTracks, 0);
      expect(toast(), AppStrings.libraryUpdateFailed);
    });
  });

  group('sesión', () {
    test('al cerrar sesión se vacía todo', () async {
      await start();
      await controller().like('t-1');
      await pumpEventQueue();

      session().signInAs(null);
      await pumpEventQueue();

      expect(state().likedOverrides, isEmpty);
      expect(state().summary, isNull);
    });

    test('una respuesta tardía de la sesión anterior no se aplica ni '
        'avisa', () async {
      await start();
      server.failWith = LibrarySavesErrorCode.network;
      final Completer<void> gate = Completer<void>();
      server.writeGate = gate.future;
      final Future<LibrarySavesErrorCode?> write = controller().like('t-1');

      session().signInAs(null);
      await pumpEventQueue();
      gate.complete();
      await write;
      await pumpEventQueue();

      expect(state().likedOverrides, isEmpty);
      expect(state().summary, isNull);
      expect(toast(), isNull);
    });

    test('lo que esperaba turno no se manda con la sesión del siguiente '
        'usuario', () async {
      await start();
      final Completer<void> gate = Completer<void>();
      server.writeGate = gate.future;
      final Future<LibrarySavesErrorCode?> first = controller().like('t-1');
      final Future<LibrarySavesErrorCode?> second = controller().unlike('t-1');
      await pumpEventQueue();

      session().signInAs(null);
      await pumpEventQueue();
      session().signInAs('user-b');
      server.writeGate = null;
      gate.complete();
      await first;
      await second;
      await pumpEventQueue();

      expect(server.calls.where((String c) => c.startsWith('unlike')), isEmpty);
      expect(state().likedOverrides, isEmpty);
    });

    test(
      'un resumen tardío de la sesión anterior no entra en la nueva',
      () async {
        await start(liked: <String>{'t-1', 't-2', 't-3'});
        final Completer<void> hold = Completer<void>();
        server.holdNextRead = hold;
        final Future<void> staleReload = controller().reloadSummary();
        await pumpEventQueue();

        session().signInAs(null);
        await pumpEventQueue();
        hold.complete();
        await staleReload;

        expect(state().summary, isNull);
      },
    );
  });
}
