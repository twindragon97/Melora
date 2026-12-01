// M30 B7: las diez sombras negras que estaban escritas a mano (siete al 95%,
// tres al 90%) pasan a tokens. En oscuro cada una tiene que seguir valiendo
// exactamente lo que valía: esta prueba fija esos valores.

import 'package:flutter/painting.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/theme/app_colors.dart';
import 'package:melora_client/app/theme/app_palette.dart';

void main() {
  tearDown(() => AppColors.activate(AppPalette.dark));

  test('en oscuro, las sombras al 95% siguen siendo negro al 95%', () {
    AppColors.activate(AppPalette.dark);
    expect(AppColors.elevationShadow, const Color(0xF2000000));
    expect(AppColors.modalShadow, const Color(0xF2000000));
  });

  test('en oscuro, la sombra al 90% (--sh90) es negro al 90%', () {
    AppColors.activate(AppPalette.dark);
    expect(AppColors.heavyShadow, const Color(0xE6000000));
  });

  test('el velo del panel flotante no cambia: sigue siendo negro al 70%', () {
    AppColors.activate(AppPalette.dark);
    expect(AppColors.overlayShadow, const Color(0xB3000000));
  });

  test('en claro, las sombras del diseño son tinta azul, no negro', () {
    AppColors.activate(AppPalette.light);
    expect(AppColors.elevationShadow, const Color(0x52262A58));
    expect(AppColors.modalShadow, const Color(0x52262A58));
    expect(AppColors.heavyShadow, const Color(0x47262A58));
  });
}
