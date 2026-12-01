import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/theme/app_colors.dart';
import 'package:melora_client/app/theme/app_palette.dart';
import 'package:melora_client/app/theme/melora_theme.dart';

void main() {
  tearDown(() => AppColors.activate(AppPalette.dark));

  void expectThemeUsesOnly(ThemeData theme, AppPalette palette) {
    final TextTheme text = theme.textTheme;
    expect(text.bodyMedium!.color, palette.textMuted);
    expect(text.bodySmall!.color, palette.textMuted);
    expect(text.labelMedium!.color, palette.textMuted);
    expect(text.labelSmall!.color, palette.textMuted);
    expect(text.titleLarge!.color, palette.textPrimary);
    expect(text.displayLarge!.color, palette.textPrimary);
    expect(text.titleMedium!.color, palette.textPrimary);
    expect(text.titleSmall!.color, palette.textPrimary);
    expect(text.labelLarge!.color, palette.textPrimary);
    expect(
      theme.elevatedButtonTheme.style!.textStyle!
          .resolve(<WidgetState>{})!
          .color,
      palette.textPrimary,
    );
    expect(
      theme.outlinedButtonTheme.style!.textStyle!
          .resolve(<WidgetState>{})!
          .color,
      palette.textPrimary,
    );
    expect(
      theme.textButtonTheme.style!.textStyle!.resolve(<WidgetState>{})!.color,
      palette.textPrimary,
    );
    expect(theme.dialogTheme.titleTextStyle!.color, palette.textPrimary);
    expect(theme.dialogTheme.contentTextStyle!.color, palette.textMuted);
  }

  test('el tema claro no hereda el texto de la paleta oscura activa', () {
    AppColors.activate(AppPalette.dark);
    expect(AppPalette.light.textPrimary, isNot(AppPalette.dark.textPrimary));
    expectThemeUsesOnly(
      MeloraTheme.mobile(palette: AppPalette.light),
      AppPalette.light,
    );
    expectThemeUsesOnly(
      MeloraTheme.desktop(palette: AppPalette.light),
      AppPalette.light,
    );
  });

  test('el tema oscuro no hereda el texto de la paleta clara activa', () {
    AppColors.activate(AppPalette.light);
    expectThemeUsesOnly(
      MeloraTheme.mobile(palette: AppPalette.dark),
      AppPalette.dark,
    );
    expectThemeUsesOnly(
      MeloraTheme.desktop(palette: AppPalette.dark),
      AppPalette.dark,
    );
  });
}
