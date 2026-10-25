// M15 V2: RotationSlide anima solo cuando se pone una rotacion nueva. Un
// desplazamiento de la lista o una fila que desaparece, aunque haya una
// rotacion puesta, no arrancan ningun deslizamiento.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/state/rotation_optimism.dart';
import 'package:melora_client/ui/rotation_slide.dart';

class _Layer extends RotationOptimismController {
  @override
  List<RotationEntry> build() => const <RotationEntry>[];

  void put(int token, String rowKey) => state = <RotationEntry>[
    RotationEntry(token: token, rowKey: rowKey, batchKeys: const <String>{}),
  ];

  void clearAll() => state = const <RotationEntry>[];
}

const double _rowHeight = 100;

/// Anota donde se pinta de verdad cada fila: el desplazamiento del deslizamiento
/// no cambia la posicion de layout, solo el desplazamiento de pintado, que es lo
/// que llega a `canvas`.
class _PaintProbe extends CustomPainter {
  _PaintProbe(this.id, this.paintedY);

  final String id;
  final Map<String, double> paintedY;

  @override
  void paint(Canvas canvas, Size size) {
    paintedY[id] = canvas.getTransform()[13];
  }

  @override
  bool shouldRepaint(covariant CustomPainter oldDelegate) => true;
}

void main() {
  late ValueNotifier<List<String>> order;
  late ScrollController scroll;
  late Map<String, double> paintedY;

  Future<ProviderContainer> pumpList(WidgetTester tester) async {
    paintedY = <String, double>{};
    order = ValueNotifier<List<String>>(<String>[
      for (int i = 0; i < 20; i++) 'r$i',
    ]);
    scroll = ScrollController();
    addTearDown(order.dispose);
    addTearDown(scroll.dispose);
    await tester.pumpWidget(
      ProviderScope(
        overrides: [rotationOptimismProvider.overrideWith(_Layer.new)],
        child: MaterialApp(
          home: Scaffold(
            body: ValueListenableBuilder<List<String>>(
              valueListenable: order,
              // Como Downloads: una columna con claves dentro de un scroll,
              // donde todas las filas existen aunque no se vean.
              builder: (BuildContext context, List<String> ids, _) =>
                  SingleChildScrollView(
                    controller: scroll,
                    child: Column(
                      children: <Widget>[
                        for (final String id in ids)
                          SizedBox(
                            key: ValueKey<String>('box-$id'),
                            height: _rowHeight,
                            child: RotationSlide(
                              key: ValueKey<String>(id),
                              rowKey: id,
                              child: CustomPaint(
                                painter: _PaintProbe(id, paintedY),
                                child: Text(id),
                              ),
                            ),
                          ),
                      ],
                    ),
                  ),
            ),
          ),
        ),
      ),
    );
    return ProviderScope.containerOf(tester.element(find.byType(Column).first));
  }

  _Layer layerOf(ProviderContainer container) =>
      container.read(rotationOptimismProvider.notifier) as _Layer;

  testWidgets('una rotacion nueva que mueve filas arranca el deslizamiento', (
    tester,
  ) async {
    final ProviderContainer container = await pumpList(tester);

    layerOf(container).put(1, 'r2');
    order.value = <String>['r2', ...order.value.where((id) => id != 'r2')];
    await tester.pump();
    await tester.pump();

    expect(tester.hasRunningAnimations, isTrue);
    await tester.pump(rotationSlideDuration * 2);
    expect(tester.hasRunningAnimations, isFalse);
  });

  testWidgets('el primer fotograma tras rotar pinta la fila en su sitio viejo', (
    tester,
  ) async {
    final ProviderContainer container = await pumpList(tester);
    final double before = paintedY['r2']!;

    layerOf(container).put(1, 'r2');
    order.value = <String>['r2', ...order.value.where((id) => id != 'r2')];
    await tester.pump();

    expect(paintedY['r2'], closeTo(before, 0.5), reason: 'sin destello');
    await tester.pump();
    await tester.pump(rotationSlideDuration * 2);
    expect(paintedY['r2'], closeTo(before - 2 * _rowHeight, 0.5));
  });

  testWidgets('una segunda rotacion a medio deslizamiento no da saltos', (
    tester,
  ) async {
    final ProviderContainer container = await pumpList(tester);
    layerOf(container).put(1, 'r2');
    order.value = <String>['r2', ...order.value.where((id) => id != 'r2')];
    await tester.pump();
    await tester.pump();
    await tester.pump(rotationSlideDuration ~/ 2);
    final Map<String, double> mid = Map<String, double>.of(paintedY);

    layerOf(container).put(2, 'r5');
    order.value = <String>['r5', ...order.value.where((id) => id != 'r5')];
    await tester.pump();

    // Las filas que ya se movian (r2 y r0) y la tocada (r5) siguen donde se
    // veian: la segunda rotacion parte de la posicion visible.
    for (final String id in <String>['r2', 'r0', 'r5']) {
      expect(paintedY[id], closeTo(mid[id]!, 0.5), reason: id);
    }
    await tester.pump();
    await tester.pump(rotationSlideDuration * 2);
    expect(tester.hasRunningAnimations, isFalse);
  });

  testWidgets('una unica rotacion que falla desliza la fila de vuelta', (
    tester,
  ) async {
    final ProviderContainer container = await pumpList(tester);
    final List<String> original = order.value;
    layerOf(container).put(1, 'r2');
    order.value = <String>['r2', ...original.where((id) => id != 'r2')];
    await tester.pump();
    await tester.pump();
    await tester.pump(rotationSlideDuration * 2);
    expect(tester.hasRunningAnimations, isFalse);
    final double atTop = paintedY['r2']!;

    // Falla: la capa se queda sin rotaciones y la lista vuelve a su orden.
    layerOf(container).clearAll();
    order.value = original;
    await tester.pump();

    expect(paintedY['r2'], closeTo(atTop, 0.5), reason: 'sin salto');
    await tester.pump();
    expect(tester.hasRunningAnimations, isTrue);
    await tester.pump(rotationSlideDuration * 2);
    expect(tester.hasRunningAnimations, isFalse);
  });

  testWidgets('con la rotacion puesta, desplazar la lista no desliza nada', (
    tester,
  ) async {
    final ProviderContainer container = await pumpList(tester);
    layerOf(container).put(1, 'r2');
    await tester.pump();
    await tester.pump();

    scroll.jumpTo(250);
    await tester.pump();
    await tester.pump();
    scroll.jumpTo(40);
    await tester.pump();
    await tester.pump();

    expect(tester.hasRunningAnimations, isFalse);
  });

  testWidgets('con la rotacion puesta, una fila que desaparece no desliza '
      'las de debajo', (tester) async {
    final ProviderContainer container = await pumpList(tester);
    layerOf(container).put(1, 'r2');
    await tester.pump();
    await tester.pump();

    expect(tester.hasRunningAnimations, isFalse, reason: 'tras poner la capa');
    order.value = order.value.where((id) => id != 'r0').toList();
    await tester.pump();
    await tester.pump();

    expect(tester.getTopLeft(find.text('r1')).dy, lessThan(_rowHeight));
    expect(tester.hasRunningAnimations, isFalse);
  });
}
