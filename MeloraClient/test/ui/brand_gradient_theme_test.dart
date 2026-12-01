// M30 A2c: el degradado de marca (azul→violeta→magenta, cian en escritorio) es
// la identidad de Melora y NO cambia con el tema. Todos los degradados de
// `AppGradients` se construyen con `blue`, `violet`, `pink` y `cyan`; esos
// cuatro tokens valen lo mismo en las dos paletas, y lo que se oscurece para
// leerse sobre claro son sus variantes `*Light`.

import 'package:flutter/painting.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/theme/app_colors.dart';
import 'package:melora_client/app/theme/app_gradients.dart';
import 'package:melora_client/app/theme/app_palette.dart';

List<List<Color>> _brandGradients() => <List<Color>>[
  AppGradients.cta.colors,
  AppGradients.ctaCyan.colors,
  AppGradients.navCount.colors,
  AppGradients.ctaCyanDiagonal.colors,
  AppGradients.progressCyan.colors,
  AppGradients.actionCyan.colors,
  AppGradients.queueSource.colors,
  AppGradients.action.colors,
  AppGradients.progress.colors,
  AppGradients.playSmall.colors,
  AppGradients.playLarge.colors,
  AppGradients.navActive.colors,
  AppGradients.badge.colors,
  AppGradients.newBadge.colors,
  AppGradients.likedDot.colors,
  AppGradients.avatarHome.colors,
  AppGradients.avatarProfile.colors,
];

void main() {
  tearDown(() => AppColors.activate(AppPalette.dark));

  test('los degradados de marca son los mismos en oscuro y en claro', () {
    AppColors.activate(AppPalette.dark);
    final List<List<Color>> dark = _brandGradients();
    AppColors.activate(AppPalette.light);
    final List<List<Color>> light = _brandGradients();

    expect(light, dark);
  });

  test('los cuatro colores de marca no cambian con el tema', () {
    expect(AppPalette.light.blue, AppPalette.dark.blue);
    expect(AppPalette.light.violet, AppPalette.dark.violet);
    expect(AppPalette.light.pink, AppPalette.dark.pink);
    expect(AppPalette.light.cyan, AppPalette.dark.cyan);
  });

  test('el acento legible sí se oscurece en claro', () {
    expect(AppPalette.light.blueLight, const Color(0xFF1C5DD6));
    expect(
      AppPalette.light.blueLight.computeLuminance(),
      lessThan(AppPalette.dark.blueLight.computeLuminance()),
    );
  });

  test('las veladuras claras son la misma alfa sobre la tinta del diseño', () {
    expect(AppPalette.light.ink, const Color(0xFF161832));
    AppColors.activate(AppPalette.dark);
    expect(AppColors.veil(0x14), const Color(0x14FFFFFF));
    AppColors.activate(AppPalette.light);
    expect(AppColors.veil(0x14), const Color(0x14161832));
    expect(AppPalette.light.cardBorder, AppColors.veil(0x12));
  });
}
