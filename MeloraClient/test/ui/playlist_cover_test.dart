import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/ui/artwork_image.dart';
import 'package:melora_client/ui/playlist_card.dart';
import 'package:melora_client/ui/playlist_cover.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

const double _size = 100;

Widget _host(
  List<String> tiles, {
  bool disableAnimations = false,
  CoverGloss gloss = CoverGloss.cover,
  bool decorative = false,
}) {
  return ProviderScope(
    child: MaterialApp(
      home: MediaQuery(
        data: MediaQueryData(disableAnimations: disableAnimations),
        child: Scaffold(
          body: Center(
            child: PlaylistCover(
              tiles: tiles,
              fallbackLabel: 'Road Trip',
              gradientKey: 'g1',
              size: _size,
              radius: BorderRadius.circular(12),
              gloss: gloss,
              decorative: decorative,
            ),
          ),
        ),
      ),
    ),
  );
}

Finder _images() => find.byType(ArtworkImage);

List<ClipRRect> _roundedClips(WidgetTester tester) => tester
    .widgetList<ClipRRect>(find.byType(ClipRRect))
    .where((ClipRRect clip) => clip.borderRadius != BorderRadius.zero)
    .toList();

class _ReduceMotion implements ui.AccessibilityFeatures {
  const _ReduceMotion();

  @override
  bool get reduceMotion => true;

  @override
  dynamic noSuchMethod(Invocation invocation) => false;
}

void main() {
  testWidgets('4 ids: cuatro celdas de size/2 y un solo recorte con radio', (
    WidgetTester tester,
  ) async {
    await tester.pumpWidget(_host(<String>['a', 'b', 'c', 'd']));

    expect(_images(), findsNWidgets(4));
    for (final ArtworkImage cell in tester.widgetList<ArtworkImage>(
      _images(),
    )) {
      expect(cell.size, _size / 2);
      expect(cell.radius, BorderRadius.zero);
      expect(cell.gloss, CoverGloss.none);
    }
    expect(_roundedClips(tester), hasLength(1));
    expect(
      _roundedClips(tester).single.borderRadius,
      BorderRadius.circular(12),
    );
  });

  testWidgets('celda sin nada en el almacen: degradado, sin iniciales', (
    WidgetTester tester,
  ) async {
    await tester.pumpWidget(_host(<String>['a', 'b', 'c', 'd']));

    expect(find.byType(Text), findsNothing);
  });

  testWidgets('1 id: una portada a tamano completo con radio del sitio', (
    WidgetTester tester,
  ) async {
    await tester.pumpWidget(_host(<String>['a']));

    final ArtworkImage image = tester.widget<ArtworkImage>(_images());
    expect(image.size, _size);
    expect(image.radius, BorderRadius.circular(12));
    expect(image.gloss, CoverGloss.cover);
  });

  testWidgets('0 ids: el degradado con iniciales de siempre', (
    WidgetTester tester,
  ) async {
    await tester.pumpWidget(_host(<String>[]));

    expect(_images(), findsOneWidget);
    expect(find.text('RT'), findsOneWidget);
  });

  testWidgets('2 o 5 ids: se usa solo la primera', (WidgetTester tester) async {
    for (final List<String> tiles in <List<String>>[
      <String>['a', 'b'],
      <String>['a', 'b', 'c', 'd', 'e'],
    ]) {
      await tester.pumpWidget(_host(tiles));
      expect(_images(), findsOneWidget);
      expect(tester.widget<ArtworkImage>(_images()).size, _size);
    }
  });

  testWidgets('una sola etiqueta semantica para toda la portada', (
    WidgetTester tester,
  ) async {
    final SemanticsHandle handle = tester.ensureSemantics();
    await tester.pumpWidget(_host(<String>['a', 'b', 'c', 'd']));

    expect(
      find.bySemanticsLabel(AppStrings.playlistCoverLabel('Road Trip')),
      findsOneWidget,
    );
    expect(find.bySemanticsLabel(RegExp('.+')), findsOneWidget);
    handle.dispose();
  });

  testWidgets('decorativa: ningun nodo semantico para la portada', (
    WidgetTester tester,
  ) async {
    final SemanticsHandle handle = tester.ensureSemantics();
    await tester.pumpWidget(
      _host(<String>['a', 'b', 'c', 'd'], decorative: true),
    );

    expect(find.bySemanticsLabel(RegExp('.+')), findsNothing);
    handle.dispose();
  });

  testWidgets('tarjeta de rejilla: el titulo se anuncia una sola vez', (
    WidgetTester tester,
  ) async {
    final SemanticsHandle handle = tester.ensureSemantics();
    await tester.pumpWidget(
      ProviderScope(
        child: MaterialApp(
          home: Scaffold(
            body: PlaylistCard(
              title: 'Road Trip',
              gradientKey: 'g1',
              tiles: const <String>['a', 'b', 'c', 'd'],
              onTap: () {},
            ),
          ),
        ),
      ),
    );

    // La tarjeta fusiona sus nodos: se cuentan las apariciones del titulo en
    // la etiqueta fusionada.
    final String label = tester.getSemantics(find.byType(PlaylistCard)).label;
    expect('Road Trip'.allMatches(label), hasLength(1), reason: label);
    handle.dispose();
  });

  group('cambio de composicion', () {
    testWidgets('con animaciones, a mitad de 200 ms coexisten las dos', (
      WidgetTester tester,
    ) async {
      await tester.pumpWidget(_host(<String>[]));
      await tester.pumpWidget(_host(<String>['a', 'b', 'c', 'd']));
      await tester.pump(const Duration(milliseconds: 100));

      expect(_images(), findsNWidgets(5));

      await tester.pump(const Duration(milliseconds: 150));
      expect(_images(), findsNWidgets(4));
    });

    testWidgets('con disableAnimations es inmediato', (
      WidgetTester tester,
    ) async {
      await tester.pumpWidget(_host(<String>[], disableAnimations: true));
      await tester.pumpWidget(
        _host(<String>['a', 'b', 'c', 'd'], disableAnimations: true),
      );
      await tester.pump();

      expect(_images(), findsNWidgets(4));
    });

    testWidgets('con reducir movimiento es inmediato', (
      WidgetTester tester,
    ) async {
      tester.platformDispatcher.accessibilityFeaturesTestValue =
          const _ReduceMotion();
      addTearDown(
        tester.platformDispatcher.clearAccessibilityFeaturesTestValue,
      );

      await tester.pumpWidget(_host(<String>['a']));
      await tester.pumpWidget(_host(<String>['a', 'b', 'c', 'd']));
      await tester.pump();

      expect(_images(), findsNWidgets(4));
    });
  });
}
