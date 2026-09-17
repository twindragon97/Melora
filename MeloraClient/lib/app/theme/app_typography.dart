import 'package:flutter/widgets.dart';

import 'app_colors.dart';
import 'melora_shell.dart';

/// Catálogo tipográfico único de Melora.
///
/// El diseño usa Plus Jakarta Sans (400-800), pero hasta que el owner
/// apruebe empaquetar el fichero de fuente (SIL OFL) en el repositorio,
/// [fontFamily] es `null` y la app usa la fuente del sistema con los mismos
/// tamaños y pesos. Cambiarla por el nombre de la familia empaquetada es
/// una sola línea. Ningún otro fichero de la app declara `fontFamily`.
abstract final class AppTypography {
  AppTypography._();

  static const String? fontFamily = null;

  // Títulos de pantalla: divergen entre móvil (23-25 px) y desktop
  // (28-30 px). Se resuelven con [screenTitle].
  static const TextStyle _screenTitleMobile = TextStyle(
    fontFamily: fontFamily,
    fontSize: 24,
    fontWeight: FontWeight.w700,
    color: AppColors.textPrimary,
  );

  static const TextStyle _screenTitleDesktop = TextStyle(
    fontFamily: fontFamily,
    fontSize: 29,
    fontWeight: FontWeight.w700,
    color: AppColors.textPrimary,
  );

  /// Título de pantalla, con el tamaño que corresponde a cada shell.
  static TextStyle screenTitle(MeloraShell shell) {
    switch (shell) {
      case MeloraShell.mobile:
        return _screenTitleMobile;
      case MeloraShell.desktop:
        return _screenTitleDesktop;
    }
  }

  /// Hero de desktop (46 px). No tiene equivalente móvil.
  static const TextStyle heroDesktop = TextStyle(
    fontFamily: fontFamily,
    fontSize: 46,
    fontWeight: FontWeight.w800,
    color: AppColors.textPrimary,
  );

  static const TextStyle sectionTitle = TextStyle(
    fontFamily: fontFamily,
    fontSize: 18,
    fontWeight: FontWeight.w700,
    color: AppColors.textStrong,
  );

  static const TextStyle rowTitle = TextStyle(
    fontFamily: fontFamily,
    fontSize: 15,
    fontWeight: FontWeight.w600,
    color: AppColors.textPrimary,
  );

  static const TextStyle rowSubtitle = TextStyle(
    fontFamily: fontFamily,
    fontSize: 13,
    fontWeight: FontWeight.w400,
    color: AppColors.textSecondary,
  );

  static const TextStyle statusLabel = TextStyle(
    fontFamily: fontFamily,
    fontSize: 12,
    fontWeight: FontWeight.w600,
    letterSpacing: 0.2,
    color: AppColors.textSecondary,
  );

  static const TextStyle body = TextStyle(
    fontFamily: fontFamily,
    fontSize: 14,
    fontWeight: FontWeight.w400,
    color: AppColors.textStrong,
  );

  static const TextStyle caption = TextStyle(
    fontFamily: fontFamily,
    fontSize: 12,
    fontWeight: FontWeight.w400,
    color: AppColors.textMuted,
  );

  static const TextStyle button = TextStyle(
    fontFamily: fontFamily,
    fontSize: 14,
    fontWeight: FontWeight.w700,
    color: AppColors.textPrimary,
  );
}
