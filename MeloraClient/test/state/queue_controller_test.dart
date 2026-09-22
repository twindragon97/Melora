// Pruebas de `QueueController` (bloque B3b): `playNext`, `addToQueue`,
// `reorder` con la semántica de `ReorderableListView`, `clear` y `jumpTo`.

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/state/queue_controller.dart';

void main() {
  late ProviderContainer container;

  setUp(() {
    container = ProviderContainer();
    addTearDown(container.dispose);
  });

  QueueController controller() =>
      container.read(queueControllerProvider.notifier);

  QueueState state() => container.read(queueControllerProvider);

  test('setQueue fija la cola, el índice de arranque y el contexto', () {
    controller().setQueue(
      <String>['a', 'b', 'c'],
      startIndex: 1,
      fromLabel: 'Playlist · Rock Classics',
      fromRouteTarget: '/playlist/rock-classics',
    );

    expect(state().trackIds, <String>['a', 'b', 'c']);
    expect(state().currentIndex, 1);
    expect(state().playingFromLabel, 'Playlist · Rock Classics');
    expect(state().playingFromRouteTarget, '/playlist/rock-classics');
    expect(controller().nowPlayingTrackId, 'b');
    expect(controller().upNextTrackIds, <String>['c']);
  });

  test('playNext inserta justo detrás de la pista actual', () {
    controller().setQueue(<String>['a', 'b', 'c'], startIndex: 0);
    controller().playNext('x');

    expect(state().trackIds, <String>['a', 'x', 'b', 'c']);
    expect(controller().nowPlayingTrackId, 'a');
    expect(controller().upNextTrackIds, <String>['x', 'b', 'c']);
  });

  test('playNext en una cola vacía deja la pista como actual', () {
    controller().playNext('a');

    expect(state().trackIds, <String>['a']);
    expect(state().currentIndex, 0);
    expect(controller().nowPlayingTrackId, 'a');
  });

  test('addToQueue añade al final sin tocar la pista actual', () {
    controller().setQueue(<String>['a', 'b'], startIndex: 0);
    controller().addToQueue('x');

    expect(state().trackIds, <String>['a', 'b', 'x']);
    expect(controller().nowPlayingTrackId, 'a');
    expect(controller().upNextTrackIds, <String>['b', 'x']);
  });

  group('reorder (semántica de ReorderableListView)', () {
    test('mover un elemento hacia abajo aplica el ajuste de índice', () {
      controller().setQueue(<String>['a', 'b', 'c'], startIndex: 0);
      // Mover 'a' (índice 0) a la posición 2 del ReorderableListView:
      // resultado esperado ['b', 'a', 'c'].
      controller().reorder(0, 2);

      expect(state().trackIds, <String>['b', 'a', 'c']);
    });

    test('mover un elemento hacia arriba no necesita ajuste', () {
      controller().setQueue(<String>['a', 'b', 'c'], startIndex: 0);
      controller().reorder(2, 0);

      expect(state().trackIds, <String>['c', 'a', 'b']);
    });

    test('el índice de la pista actual sigue a la pista movida', () {
      controller().setQueue(<String>['a', 'b', 'c'], startIndex: 1);
      controller().reorder(1, 3); // mueve 'b' (actual) al final

      expect(state().trackIds, <String>['a', 'c', 'b']);
      expect(controller().nowPlayingTrackId, 'b');
    });

    test('el índice de la pista actual se ajusta cuando otra la adelanta', () {
      controller().setQueue(<String>['a', 'b', 'c'], startIndex: 2);
      controller().reorder(0, 2); // 'a' pasa a estar detrás de 'c'

      expect(state().trackIds, <String>['b', 'a', 'c']);
      expect(controller().nowPlayingTrackId, 'c');
    });
  });

  test('clear vacía Next up pero conserva la pista en reproducción', () {
    controller().setQueue(<String>['a', 'b', 'c'], startIndex: 1);
    controller().clear();

    expect(state().trackIds, <String>['b']);
    expect(state().currentIndex, 0);
    expect(controller().nowPlayingTrackId, 'b');
    expect(controller().upNextTrackIds, isEmpty);
  });

  test('clear en una cola sin pista actual la deja vacía', () {
    controller().clear();

    expect(state().trackIds, isEmpty);
    expect(state().currentIndex, -1);
    expect(controller().nowPlayingTrackId, isNull);
  });

  group('jumpTo', () {
    test('cambia el índice actual sin tocar el orden', () {
      controller().setQueue(<String>['a', 'b', 'c'], startIndex: 0);
      controller().jumpTo(2);

      expect(state().trackIds, <String>['a', 'b', 'c']);
      expect(controller().nowPlayingTrackId, 'c');
    });

    test('un índice fuera de rango se ignora', () {
      controller().setQueue(<String>['a', 'b'], startIndex: 0);
      controller().jumpTo(5);

      expect(controller().nowPlayingTrackId, 'a');
    });
  });

  test('removeAt de la pista actual pasa a la siguiente', () {
    controller().setQueue(<String>['a', 'b', 'c'], startIndex: 0);
    controller().removeAt(0);

    expect(state().trackIds, <String>['b', 'c']);
    expect(controller().nowPlayingTrackId, 'b');
  });

  group('setShuffle', () {
    test('baraja de verdad y deja la pista actual en su sitio', () {
      final List<String> original = <String>[
        'a',
        'b',
        'c',
        'd',
        'e',
        'f',
        'g',
        'h',
      ];
      controller().setQueue(original, startIndex: 2);

      controller().setShuffle(true);

      expect(controller().isShuffled, isTrue);
      expect(state().trackIds, isNot(original));
      expect(state().trackIds.toSet(), original.toSet());
      expect(state().trackIds[2], 'c');
      expect(controller().nowPlayingTrackId, 'c');
    });

    test('el orden barajado es determinista entre ejecuciones', () {
      final List<String> original = <String>[
        'a',
        'b',
        'c',
        'd',
        'e',
        'f',
        'g',
        'h',
      ];
      controller().setQueue(original, startIndex: 0);
      controller().setShuffle(true);
      final List<String> first = List<String>.of(state().trackIds);

      final ProviderContainer other = ProviderContainer();
      addTearDown(other.dispose);
      final QueueController otherController = other.read(
        queueControllerProvider.notifier,
      );
      otherController.setQueue(original, startIndex: 0);
      otherController.setShuffle(true);

      expect(other.read(queueControllerProvider).trackIds, first);
    });

    test('desactivarlo restaura el orden original y sigue la misma pista', () {
      final List<String> original = <String>[
        'a',
        'b',
        'c',
        'd',
        'e',
        'f',
        'g',
        'h',
      ];
      controller().setQueue(original, startIndex: 2);
      controller().setShuffle(true);
      controller().jumpTo(5);
      final String? playingWhileShuffled = controller().nowPlayingTrackId;

      controller().setShuffle(false);

      expect(controller().isShuffled, isFalse);
      expect(state().trackIds, original);
      expect(controller().nowPlayingTrackId, playingWhileShuffled);
    });

    test('al restaurar conserva lo añadido durante el shuffle', () {
      controller().setQueue(<String>['a', 'b', 'c'], startIndex: 0);
      controller().setShuffle(true);
      controller().addToQueue('nueva');

      controller().setShuffle(false);

      expect(state().trackIds, <String>['a', 'b', 'c', 'nueva']);
    });

    test('al restaurar no resucita lo que se quitó durante el shuffle', () {
      controller().setQueue(<String>['a', 'b', 'c'], startIndex: 0);
      controller().setShuffle(true);
      final int indexOfB = state().trackIds.indexOf('b');
      controller().removeAt(indexOfB);

      controller().setShuffle(false);

      expect(state().trackIds, <String>['a', 'c']);
    });

    test('llamarlo dos veces con el mismo valor no cambia nada', () {
      controller().setQueue(<String>['a', 'b', 'c', 'd'], startIndex: 0);
      controller().setShuffle(true);
      final List<String> afterFirst = List<String>.of(state().trackIds);

      controller().setShuffle(true);

      expect(state().trackIds, afterFirst);
    });
  });

  // Regresión: con el aleatorio ya activo, "Play" en otra lista la cargaba en
  // orden, porque `setShuffle(true)` no hacía nada con el interruptor ya
  // encendido.
  test('setQueue con el aleatorio activo baraja la cola nueva', () {
    controller().setQueue(<String>['x', 'y']);
    controller().setShuffle(true);

    final List<String> ordered = <String>[for (int i = 0; i < 12; i++) 't$i'];
    controller().setQueue(ordered);

    expect(state().trackIds, isNot(ordered));
    expect(state().trackIds.toSet(), ordered.toSet());
    expect(state().currentIndex, 0);

    // Al apagarlo vuelve el orden de la lista.
    controller().setShuffle(false);
    expect(state().trackIds, ordered);
  });
}
