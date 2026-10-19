// Pruebas de `QueueController` (bloque B3b): `playNext`, `addToQueue`,
// `reorder` con la semántica de `ReorderableListView`, `clear` y `jumpTo`.

import 'dart:math';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/state/queue_controller.dart';

// Las pruebas fijan la fuente de azar para que el orden sea reproducible; la
// producción usa un `Random()` sin semilla (`shuffleRandomProvider`).
List<Override> _seededShuffle() => <Override>[
  shuffleRandomProvider.overrideWithValue(Random(20260916)),
];

void main() {
  late ProviderContainer container;

  setUp(() {
    container = ProviderContainer(overrides: _seededShuffle());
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

  test('quitar la que suena deja la siguiente en el historial del aleatorio', () {
    controller().setQueue(<String>['a', 'b', 'c', 'd', 'e'], startIndex: 0);
    controller().removeAt(0); // b pasa a sonar sin pasar por jumpTo
    controller().jumpTo(1); // c
    controller().setShuffle(true);

    // b ya sonó: queda detrás de la actual para Anterior, no vuelve a Next up.
    expect(state().trackIds.first, 'b');
    expect(controller().nowPlayingTrackId, 'c');
    expect(state().currentIndex, 1);
  });

  group('setShuffle', () {
    final List<String> original = <String>['a', 'b', 'c', 'd', 'e', 'f', 'g'];

    test('encenderlo pone la actual la primera y baraja todo lo demás', () {
      controller().setQueue(original, startIndex: 3);

      controller().setShuffle(true);

      expect(controller().isShuffled, isTrue);
      expect(controller().nowPlayingTrackId, 'd');
      expect(state().currentIndex, 0);
      expect(state().trackIds.first, 'd');
      expect(state().trackIds.toSet(), original.toSet());
      expect(state().trackIds.length, original.length);
      expect(state().trackIds, isNot(original));
    });

    test('el orden barajado es determinista entre ejecuciones', () {
      controller().setQueue(original, startIndex: 0);
      controller().setShuffle(true);
      final List<String> first = List<String>.of(state().trackIds);

      final ProviderContainer other = ProviderContainer(
        overrides: _seededShuffle(),
      );
      addTearDown(other.dispose);
      final QueueController otherController = other.read(
        queueControllerProvider.notifier,
      );
      otherController.setQueue(original, startIndex: 0);
      otherController.setShuffle(true);

      expect(other.read(queueControllerProvider).trackIds, first);
    });

    // Escenario del owner (M10): Liked Songs, pulsar una pista, aleatorio,
    // sonar unas cuantas, quitar el aleatorio. Como Spotify, "Next up" es lo
    // que sigue a la actual en el orden original, sin dar la vuelta.
    test('desactivarlo tras sonar varias deja Next up con lo que sigue a la '
        'actual en el orden original', () {
      controller().setQueue(original, startIndex: 2);
      controller().setShuffle(true);
      controller().jumpTo(3);
      final String current = controller().nowPlayingTrackId!;

      controller().setShuffle(false);

      final int at = original.indexOf(current);
      expect(controller().nowPlayingTrackId, current);
      expect(state().trackIds, original);
      expect(controller().upNextTrackIds, original.sublist(at + 1));
    });

    test('desactivarlo con la actual la última del orden original deja Next '
        'up vacío (Spotify sin repetir) y no quita nada', () {
      controller().setQueue(original, startIndex: 6);
      controller().setShuffle(true);
      // Tras barajar la actual es la primera; se suena la 'g' de nuevo.
      expect(controller().nowPlayingTrackId, 'g');

      controller().setShuffle(false);

      expect(controller().nowPlayingTrackId, 'g');
      expect(controller().upNextTrackIds, isEmpty);
      expect(state().trackIds, original);
    });

    test(
      'lo anterior a la actual en el orden original queda como ya sonado',
      () {
        controller().setQueue(original, startIndex: 4);
        controller().setShuffle(true);

        controller().setShuffle(false);

        expect(state().trackIds.sublist(0, state().currentIndex), <String>[
          'a',
          'b',
          'c',
          'd',
        ]);
        expect(controller().upNextTrackIds, <String>['f', 'g']);
      },
    );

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

    // Anterior debe recorrer lo que de verdad sonó, no lo que quedó por detrás
    // tras barajar (revisión M10, M1).
    test(
      'tras sonar 1..4 y activar el aleatorio en 5, Anterior vuelve a 4 y 3',
      () {
        final List<String> ids = <String>[
          '1',
          '2',
          '3',
          '4',
          '5',
          '6',
          '7',
          '8',
        ];
        controller().setQueue(ids, startIndex: 0);
        for (int i = 1; i <= 4; i++) {
          controller().jumpTo(i);
        }
        controller().setShuffle(true);

        expect(controller().nowPlayingTrackId, '5');
        expect(state().trackIds.sublist(0, 4), <String>['1', '2', '3', '4']);
        expect(controller().upNextTrackIds.toSet(), <String>{'6', '7', '8'});
        controller().jumpTo(state().currentIndex - 1);
        expect(controller().nowPlayingTrackId, '4');
        controller().jumpTo(state().currentIndex - 1);
        expect(controller().nowPlayingTrackId, '3');
      },
    );

    test('lo no sonado que estaba antes de la actual va a Next up', () {
      final List<String> ids = <String>['1', '2', '3', '4', '5', '6'];
      controller().setQueue(ids, startIndex: 4);
      controller().setShuffle(true);

      expect(controller().nowPlayingTrackId, '5');
      expect(state().currentIndex, 0);
      expect(controller().upNextTrackIds.toSet(), <String>{
        '1',
        '2',
        '3',
        '4',
        '6',
      });
    });

    // Cualquier camino que cambie la actual pasa por jumpTo/setQueue; volver a
    // una pista ya sonada recorta el historial en lugar de duplicarla.
    test(
      'volver atrás y activar el aleatorio devuelve lo posterior a Next up',
      () {
        controller().setQueue(<String>['1', '2', '3', '4', '5'], startIndex: 0);
        controller().jumpTo(1);
        controller().jumpTo(2);
        controller().jumpTo(1);
        controller().setShuffle(true);

        expect(state().trackIds.first, '1');
        expect(controller().nowPlayingTrackId, '2');
        expect(controller().upNextTrackIds.toSet(), <String>{'3', '4', '5'});
      },
    );

    // La cola manual no se distingue hoy de la de contexto (una sola lista),
    // así que lo que se puede garantizar es que lo encolado a mano durante el
    // aleatorio no se pierde ni se mueve de delante a detrás de la actual al
    // alternarlo.
    test('lo encolado a mano durante el aleatorio sobrevive a apagarlo', () {
      controller().setQueue(original, startIndex: 0);
      controller().setShuffle(true);
      controller().playNext('manual');
      expect(controller().upNextTrackIds.first, 'manual');

      controller().setShuffle(false);

      expect(state().trackIds, contains('manual'));
      expect(state().trackIds.length, original.length + 1);
    });

    test('llamarlo dos veces con el mismo valor no cambia nada', () {
      controller().setQueue(<String>['a', 'b', 'c', 'd'], startIndex: 0);
      controller().setShuffle(true);
      final List<String> afterFirst = List<String>.of(state().trackIds);

      controller().setShuffle(true);

      expect(state().trackIds, afterFirst);
    });
  });

  group('setQueue con el aleatorio activo', () {
    // Regresión: "Play" en otra lista la cargaba en orden.
    test('sin pista elegida baraja la cola nueva', () {
      controller().setQueue(<String>['x', 'y']);
      controller().setShuffle(true);

      final List<String> ordered = <String>[for (int i = 0; i < 12; i++) 't$i'];
      controller().setQueue(ordered);

      expect(state().trackIds, isNot(ordered));
      expect(state().trackIds.toSet(), ordered.toSet());
      expect(state().currentIndex, 0);
    });

    test('la pista pulsada suena la primera y el resto va detrás', () {
      controller().setShuffle(true);
      final List<String> ordered = <String>[for (int i = 0; i < 12; i++) 't$i'];

      for (final int tapped in <int>[0, 5, 11]) {
        controller().setQueue(ordered, startIndex: tapped);

        expect(controller().nowPlayingTrackId, 't$tapped');
        expect(state().currentIndex, 0);
        expect(state().trackIds.toSet(), ordered.toSet());
      }
    });

    test('apagarlo después continúa tras la pulsada en el orden original', () {
      controller().setShuffle(true);
      final List<String> ordered = <String>[for (int i = 0; i < 12; i++) 't$i'];
      controller().setQueue(ordered, startIndex: 5);

      controller().setShuffle(false);

      expect(controller().nowPlayingTrackId, 't5');
      expect(state().trackIds, ordered);
      expect(controller().upNextTrackIds, ordered.sublist(6));
    });
  });

  // Spotify baraja distinto cada vez; con semilla fija la misma lista salía
  // siempre en el mismo orden. Con 20 pistas, que dos barajados al azar
  // coincidan tiene probabilidad 1/19! (~1e-17): no es una prueba frágil.
  test('con la fuente de azar de producción, barajar dos veces la misma lista '
      'da órdenes distintos', () {
    final ProviderContainer production = ProviderContainer();
    addTearDown(production.dispose);
    final QueueController queue = production.read(
      queueControllerProvider.notifier,
    );
    final List<String> ids = <String>[for (int i = 0; i < 20; i++) 't$i'];
    queue.setQueue(ids, startIndex: 0);

    queue.setShuffle(true);
    final List<String> first = List<String>.of(
      production.read(queueControllerProvider).trackIds,
    );
    queue.setShuffle(false);
    queue.setShuffle(true);
    final List<String> second = production
        .read(queueControllerProvider)
        .trackIds;

    expect(second, isNot(first));
    expect(second.first, first.first);
    expect(second.toSet(), first.toSet());
  });
}
