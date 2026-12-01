import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/theme/app_colors.dart';
import 'package:melora_client/app/theme/app_palette.dart';
import 'package:melora_client/features/downloads/downloads_screen.dart';
import 'package:melora_client/ui/nav_icon.dart';

/// Un pintor que lee la paleta global dentro de `paint` no se repinta al
/// cambiar de tema. Aquí se exige lo contrario: el color es un campo y
/// `shouldRepaint` lo compara.
void main() {
  tearDown(() => AppColors.activate(AppPalette.dark));

  test('DashedSquarePainter se repinta al pasar de oscuro a claro', () {
    AppColors.activate(AppPalette.dark);
    final DashedSquarePainter dark = DashedSquarePainter(
      color: AppColors.veil(0x4D),
    );
    AppColors.activate(AppPalette.light);
    final DashedSquarePainter light = DashedSquarePainter(
      color: AppColors.veil(0x4D),
    );

    expect(light.shouldRepaint(dark), isTrue);
    expect(dark.shouldRepaint(dark), isFalse);
  });

  test('en oscuro, veil(0x4D) sigue siendo exactamente 0x4DFFFFFF', () {
    AppColors.activate(AppPalette.dark);
    expect(AppColors.veil(0x4D).toARGB32(), 0x4DFFFFFF);
  });

  test('NavIconPainter se repinta al pasar de oscuro a claro', () {
    for (final bool selected in <bool>[true, false]) {
      AppColors.activate(AppPalette.dark);
      final NavIconPainter dark = NavIconPainter(
        glyph: NavGlyph.home,
        selected: selected,
        strokeColor: selected ? AppColors.textPrimary : AppColors.textFaint,
      );
      AppColors.activate(AppPalette.light);
      final NavIconPainter light = NavIconPainter(
        glyph: NavGlyph.home,
        selected: selected,
        strokeColor: selected ? AppColors.textPrimary : AppColors.textFaint,
      );

      expect(light.shouldRepaint(dark), isTrue, reason: 'selected=$selected');
      expect(dark.shouldRepaint(dark), isFalse);
    }
  });
}
