import 'package:flutter/material.dart';

import 'app_colors.dart';
import 'app_spacing.dart';
import 'app_typography.dart';
import 'melora_shell.dart';

/// Construye el `ThemeData` oscuro de Melora para cada shell.
///
/// Todos los colores vienen de [AppColors]; ningún valor literal se declara
/// aquí fuera de las combinaciones de esos tokens.
abstract final class MeloraTheme {
  MeloraTheme._();

  static ThemeData mobile() => _build(MeloraShell.mobile);

  static ThemeData desktop() => _build(MeloraShell.desktop);

  static ThemeData _build(MeloraShell shell) {
    final ColorScheme colorScheme = _colorScheme();

    return ThemeData(
      brightness: Brightness.dark,
      colorScheme: colorScheme,
      scaffoldBackgroundColor: AppColors.app,
      canvasColor: AppColors.surface,
      dividerColor: AppColors.textDisabled,
      textTheme: _textTheme(shell),
      splashFactory: NoSplash.splashFactory,
      elevatedButtonTheme: ElevatedButtonThemeData(
        style: ElevatedButton.styleFrom(
          backgroundColor: AppColors.blue,
          foregroundColor: AppColors.textPrimary,
          textStyle: AppTypography.button,
          shape: RoundedRectangleBorder(
            borderRadius: BorderRadius.circular(AppSpacing.radiusPill),
          ),
        ),
      ),
      outlinedButtonTheme: OutlinedButtonThemeData(
        style: OutlinedButton.styleFrom(
          foregroundColor: AppColors.textPrimary,
          side: const BorderSide(color: AppColors.textDisabled),
          textStyle: AppTypography.button,
          shape: RoundedRectangleBorder(
            borderRadius: BorderRadius.circular(AppSpacing.radiusPill),
          ),
        ),
      ),
      textButtonTheme: TextButtonThemeData(
        style: TextButton.styleFrom(
          foregroundColor: AppColors.textSecondary,
          textStyle: AppTypography.button,
          shape: RoundedRectangleBorder(
            borderRadius: BorderRadius.circular(AppSpacing.radiusPill),
          ),
        ),
      ),
      sliderTheme: SliderThemeData(
        activeTrackColor: AppColors.blue,
        inactiveTrackColor: AppColors.surfaceRaised,
        thumbColor: AppColors.textPrimary,
        overlayColor: AppColors.blue.withValues(alpha: 0.2),
        valueIndicatorColor: AppColors.surfaceRaised,
      ),
      switchTheme: SwitchThemeData(
        thumbColor: WidgetStateProperty.resolveWith(
          (Set<WidgetState> states) => states.contains(WidgetState.selected)
              ? AppColors.textPrimary
              : AppColors.textMuted,
        ),
        trackColor: WidgetStateProperty.resolveWith(
          (Set<WidgetState> states) => states.contains(WidgetState.selected)
              ? AppColors.blue
              : AppColors.surfaceRaised,
        ),
      ),
      bottomSheetTheme: const BottomSheetThemeData(
        backgroundColor: AppColors.surfaceRaised,
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.vertical(
            top: Radius.circular(AppSpacing.radiusCardMobileLarge),
          ),
        ),
      ),
      dialogTheme: DialogThemeData(
        backgroundColor: AppColors.surfaceRaised,
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(
            AppSpacing.radiusCardDesktopLarge,
          ),
        ),
        titleTextStyle: AppTypography.sectionTitle,
        contentTextStyle: AppTypography.body,
      ),
    );
  }

  static ColorScheme _colorScheme() {
    return const ColorScheme.dark(
      brightness: Brightness.dark,
      primary: AppColors.blue,
      onPrimary: AppColors.textPrimary,
      secondary: AppColors.violet,
      onSecondary: AppColors.textPrimary,
      tertiary: AppColors.pink,
      onTertiary: AppColors.textPrimary,
      error: AppColors.error,
      onError: AppColors.textPrimary,
      surface: AppColors.surface,
      onSurface: AppColors.textPrimary,
    );
  }

  static TextTheme _textTheme(MeloraShell shell) {
    final TextStyle screenTitle = AppTypography.screenTitle(shell);

    return TextTheme(
      displayLarge: shell == MeloraShell.desktop
          ? AppTypography.heroDesktop
          : screenTitle,
      titleLarge: screenTitle,
      titleMedium: AppTypography.sectionTitle,
      titleSmall: AppTypography.rowTitle,
      bodyMedium: AppTypography.body,
      bodySmall: AppTypography.rowSubtitle,
      labelLarge: AppTypography.button,
      labelMedium: AppTypography.statusLabel,
      labelSmall: AppTypography.caption,
    );
  }
}
