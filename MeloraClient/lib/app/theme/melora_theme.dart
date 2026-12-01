import 'package:flutter/material.dart';

import 'app_palette.dart';
import 'app_spacing.dart';
import 'app_typography.dart';
import 'melora_shell.dart';

/// Construye el `ThemeData` de Melora para cada shell.
///
/// Los colores salen de la [AppPalette] que se pasa, no de la activa: así
/// `MaterialApp` puede tener a la vez el tema claro y el oscuro. Sin
/// argumentos significa oscuro (ADR-0045, decisión 4), que es lo que dan por
/// supuesto las pruebas.
abstract final class MeloraTheme {
  MeloraTheme._();

  static ThemeData mobile({AppPalette palette = AppPalette.dark}) =>
      _build(MeloraShell.mobile, palette);

  static ThemeData desktop({AppPalette palette = AppPalette.dark}) =>
      _build(MeloraShell.desktop, palette);

  static ThemeData _build(MeloraShell shell, AppPalette palette) {
    final ColorScheme colorScheme = _colorScheme(palette);

    return ThemeData(
      brightness: palette.brightness,
      colorScheme: colorScheme,
      scaffoldBackgroundColor: palette.app,
      canvasColor: palette.surface,
      dividerColor: palette.textDisabled,
      textTheme: _textTheme(shell, palette),
      splashFactory: NoSplash.splashFactory,
      elevatedButtonTheme: ElevatedButtonThemeData(
        style: ElevatedButton.styleFrom(
          backgroundColor: palette.blue,
          foregroundColor: palette.textPrimary,
          textStyle: _primary(AppTypography.button, palette),
          shape: RoundedRectangleBorder(
            borderRadius: BorderRadius.circular(AppSpacing.radiusPill),
          ),
        ),
      ),
      outlinedButtonTheme: OutlinedButtonThemeData(
        style: OutlinedButton.styleFrom(
          foregroundColor: palette.textPrimary,
          side: BorderSide(color: palette.textDisabled),
          textStyle: _primary(AppTypography.button, palette),
          shape: RoundedRectangleBorder(
            borderRadius: BorderRadius.circular(AppSpacing.radiusPill),
          ),
        ),
      ),
      textButtonTheme: TextButtonThemeData(
        style: TextButton.styleFrom(
          foregroundColor: palette.textSecondary,
          textStyle: _primary(AppTypography.button, palette),
          shape: RoundedRectangleBorder(
            borderRadius: BorderRadius.circular(AppSpacing.radiusPill),
          ),
        ),
      ),
      sliderTheme: SliderThemeData(
        activeTrackColor: palette.blue,
        inactiveTrackColor: palette.surfaceRaised,
        thumbColor: palette.textPrimary,
        overlayColor: palette.blue.withValues(alpha: 0.2),
        valueIndicatorColor: palette.surfaceRaised,
      ),
      switchTheme: SwitchThemeData(
        thumbColor: WidgetStateProperty.resolveWith(
          (Set<WidgetState> states) => states.contains(WidgetState.selected)
              ? palette.textPrimary
              : palette.textMuted,
        ),
        trackColor: WidgetStateProperty.resolveWith(
          (Set<WidgetState> states) => states.contains(WidgetState.selected)
              ? palette.blue
              : palette.surfaceRaised,
        ),
      ),
      bottomSheetTheme: BottomSheetThemeData(
        backgroundColor: palette.surfaceRaised,
        shape: const RoundedRectangleBorder(
          borderRadius: BorderRadius.vertical(
            top: Radius.circular(AppSpacing.radiusCardMobileLarge),
          ),
        ),
      ),
      dialogTheme: DialogThemeData(
        backgroundColor: palette.surfaceRaised,
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(
            AppSpacing.radiusCardDesktopLarge,
          ),
        ),
        titleTextStyle: _primary(AppTypography.sectionTitle, palette),
        contentTextStyle: _muted(AppTypography.body, palette),
      ),
    );
  }

  static ColorScheme _colorScheme(AppPalette palette) {
    // `onAccent` y no `textPrimary`: en claro el acento se oscurece para ganar
    // contraste con el fondo, así que encima va blanco (M30 A2b).
    return ColorScheme(
      brightness: palette.brightness,
      primary: palette.blue,
      onPrimary: palette.onAccent,
      secondary: palette.violet,
      onSecondary: palette.onAccent,
      tertiary: palette.pink,
      onTertiary: palette.onAccent,
      error: palette.error,
      onError: palette.onAccent,
      surface: palette.surface,
      onSurface: palette.textPrimary,
    );
  }

  /// `AppTypography` lee la paleta activa global; aquí se le pisa el color con
  /// la del argumento para que el `ThemeData` no dependa de cuál esté activa
  /// cuando se construye (los estilos de papel "texto" son `textPrimary` o
  /// `textMuted`, según `app_typography.dart`).
  static TextStyle _primary(TextStyle style, AppPalette palette) =>
      style.copyWith(color: palette.textPrimary);

  static TextStyle _muted(TextStyle style, AppPalette palette) =>
      style.copyWith(color: palette.textMuted);

  static TextTheme _textTheme(MeloraShell shell, AppPalette palette) {
    final TextStyle screenTitle = _primary(
      AppTypography.screenTitle(shell),
      palette,
    );

    return TextTheme(
      displayLarge: shell == MeloraShell.desktop
          ? _primary(AppTypography.heroDesktop, palette)
          : screenTitle,
      titleLarge: screenTitle,
      titleMedium: _primary(AppTypography.sectionTitle, palette),
      titleSmall: _primary(AppTypography.rowTitle, palette),
      bodyMedium: _muted(AppTypography.body, palette),
      bodySmall: _muted(AppTypography.rowSubtitle, palette),
      labelLarge: _primary(AppTypography.button, palette),
      labelMedium: _muted(AppTypography.statusLabel, palette),
      labelSmall: _muted(AppTypography.caption, palette),
    );
  }
}
