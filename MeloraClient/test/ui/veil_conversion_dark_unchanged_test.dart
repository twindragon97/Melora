import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/theme/app_colors.dart';
import 'package:melora_client/app/theme/app_palette.dart';
import 'package:melora_client/ui/progress_strip.dart';
import 'package:melora_client/ui/track_table_header.dart';

/// Alfas que la pieza B2 pasó de `0xAAFFFFFF` a `AppColors.veil(0xAA)`.
const List<int> _convertedAlphas = <int>[
  0x09, 0x0B, 0x0F, 0x14, 0x17, 0x1A, 0x1F, 0x24, 0x2E, 0xFF, //
  // B5: escritorio y administración.
  0x0A, 0x0D, 0x12, 0x14, 0x17, 0x1C, 0x3D, 0x4D, //
];

Color? _trackOf(WidgetTester tester) => tester
    .widgetList<ColoredBox>(
      find.descendant(
        of: find.byType(ProgressStrip),
        matching: find.byType(ColoredBox),
      ),
    )
    .first
    .color;

void main() {
  tearDown(() => AppColors.activate(AppPalette.dark));

  test('en oscuro cada veladura convertida vale exactamente el literal', () {
    AppColors.activate(AppPalette.dark);
    for (final int alpha in _convertedAlphas) {
      expect(
        AppColors.veil(alpha),
        Color((alpha << 24) | 0x00FFFFFF),
        reason: 'alfa 0x${alpha.toRadixString(16)}',
      );
    }
  });

  testWidgets('la pista de ProgressStrip: blanca en oscuro, tinta en claro', (
    WidgetTester tester,
  ) async {
    Future<void> pump() => tester.pumpWidget(
      const Directionality(
        textDirection: TextDirection.ltr,
        child: ProgressStrip(fraction: 0.5),
      ),
    );

    AppColors.activate(AppPalette.dark);
    await pump();
    expect(_trackOf(tester), const Color(0x14FFFFFF));

    AppColors.activate(AppPalette.light);
    // El widget es const e idéntico: sin desmontarlo no se reconstruye.
    await tester.pumpWidget(const SizedBox());
    await pump();
    expect(_trackOf(tester), const Color(0x14161832));
  });

  testWidgets('B5, escritorio: la línea de TrackTableHeader no cambia en '
      'oscuro y pasa a tinta en claro', (WidgetTester tester) async {
    Future<Color> dividerColor() async {
      await tester.pumpWidget(
        const MaterialApp(
          home: Scaffold(body: SizedBox(width: 1000, child: TrackTableHeader())),
        ),
      );
      final Container container = tester.widget<Container>(
        find
            .descendant(
              of: find.byType(TrackTableHeader),
              matching: find.byType(Container),
            )
            .first,
      );
      final BoxDecoration decoration = container.decoration! as BoxDecoration;
      return (decoration.border! as Border).bottom.color;
    }

    AppColors.activate(AppPalette.dark);
    expect(await dividerColor(), const Color(0x0FFFFFFF));

    AppColors.activate(AppPalette.light);
    await tester.pumpWidget(const SizedBox());
    expect(await dividerColor(), const Color(0x0F161832));
  });
}
