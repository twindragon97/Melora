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
}

const double _rowHeight = 100;

void main() {
  late ValueNotifier<List<String>> order;
  late ScrollController scroll;

  Future<ProviderContainer> pumpList(WidgetTester tester) async {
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
                              child: Text(id),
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
