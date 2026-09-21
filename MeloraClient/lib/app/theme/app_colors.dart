import 'package:flutter/widgets.dart';

import '../../domain/track.dart';

/// Paleta de color única de Melora, tomada de `ui-map.md` §4
/// (ver `docs/specifications/m0-client-architecture.md` §4).
///
/// Ningún widget declara un color literal: todo color visible en la app
/// sale de aquí.
abstract final class AppColors {
  AppColors._();

  // Fondos.
  static const Color page = Color(0xFF07080F);
  static const Color app = Color(0xFF0A0B14);
  static const Color desktopChrome = Color(0xFF0C0E1A);
  static const Color surface = Color(0xFF131524);
  static const Color surfaceRaised = Color(0xFF1C1F33);
  static const Color surfaceSunken = Color(0xFF0F111E);

  // Texto.
  static const Color textPrimary = Color(0xFFF3F4FA);
  static const Color textStrong = Color(0xFFE6E8F2);
  static const Color textSecondary = Color(0xFFB7BBD0);
  static const Color textMuted = Color(0xFF8E93AE);
  static const Color textFaint = Color(0xFF6F748F);
  static const Color textDisabled = Color(0xFF4E5372);

  // Acentos (tono principal y tono claro).
  static const Color blue = Color(0xFF2E7BFF);
  static const Color blueLight = Color(0xFF7FB0FF);
  static const Color violet = Color(0xFF8B3DFF);
  static const Color violetLight = Color(0xFFC08BFF);
  static const Color pink = Color(0xFFFF2D87);
  static const Color pinkLight = Color(0xFFFF7FB8);
  static const Color cyan = Color(0xFF00C2FF);

  // Semántica.
  static const Color success = Color(0xFF35D6A4);
  static const Color warning = Color(0xFFFFB238);
  static const Color warningLight = Color(0xFFFFC46B);
  static const Color error = Color(0xFFFF4D5E);
  static const Color errorLight = Color(0xFFFF8A95);
  static const Color errorSoft = Color(0xFFFF6B7A);

  // Opacidades de interacción y de superficie. No son colores en sí, pero
  // viven aquí porque solo tienen sentido moduladas sobre un color de la
  // paleta de arriba (bloque B4a).
  /// Opacidad aplicada a un control mientras está presionado (los tres
  /// botones de `ui/`).
  static const double pressedOpacity = 0.82;

  /// Opacidad del fondo del chip de estado en desktop, sobre el color de
  /// `colorForAvailability`.
  static const double chipBackgroundOpacity = 0.16;

  /// Opacidad mínima y máxima del pulso de los esqueletos de `LoadingState`.
  static const double skeletonPulseMinOpacity = 0.4;
  static const double skeletonPulseMaxOpacity = 0.9;

  /// Color asociado a cada estado de disponibilidad de una pista, único
  /// para toda la app.
  ///
  /// Copiado de `stateColor` del prototipo (M:L1123). `matching` no existe en
  /// el prototipo; comparte el azul de `downloading` porque también es una
  /// fase activa de la solicitud.
  static Color colorForAvailability(Availability availability) {
    switch (availability) {
      case Availability.available:
        return success;
      case Availability.downloading:
      case Availability.matching:
        return blueLight;
      case Availability.queued:
        return warning;
      case Availability.needsPick:
        return violetLight;
      case Availability.failed:
        return error;
      case Availability.notAvailable:
        return textFaint;
    }
  }

  // -------------------------------------------------------------------------
  // Superficies translúcidas del prototipo. Se usan sobre fondo oscuro, así que
  // se expresan como blanco o color con opacidad, igual que en el HTML.
  // -------------------------------------------------------------------------

  /// Borde de tarjeta: `rgba(255,255,255,.07)`.
  static const Color cardBorder = Color(0x12FFFFFF);

  /// Separador entre filas de una tarjeta: `rgba(255,255,255,.05)`.
  static const Color rowDivider = Color(0x0DFFFFFF);

  /// Relleno de botón fantasma y de botón circular: `rgba(255,255,255,.06)`.
  static const Color ghostFill = Color(0x0FFFFFFF);

  /// Relleno un punto más visible: `rgba(255,255,255,.07)`.
  static const Color ghostFillStrong = Color(0x12FFFFFF);

  /// Borde de botón fantasma: `rgba(255,255,255,.1)`.
  static const Color ghostBorder = Color(0x1AFFFFFF);

  /// Pista vacía de una barra de progreso: `rgba(255,255,255,.09)`.
  static const Color progressTrack = Color(0x17FFFFFF);

  /// Interruptor apagado: `rgba(255,255,255,.14)`.
  static const Color toggleOff = Color(0x24FFFFFF);

  /// Velo sobre una portada apagada (no disponible o fallida).
  static const Color coverDim = Color(0x9E0A0B14);

  /// Velo sobre la portada que está sonando, bajo el ecualizador.
  static const Color coverNowPlaying = Color(0x8C0A0B14);

  /// Fondo del botón "Try again": `rgba(255,77,94,.9)`.
  static const Color retryFill = Color(0xE6FF4D5E);

  /// Fondo de la píldora destructiva de Ajustes: `rgba(255,77,94,.1)`.
  static const Color destructiveFill = Color(0x1AFF4D5E);

  /// Borde de la píldora destructiva de Ajustes: `rgba(255,77,94,.25)`.
  static const Color destructiveBorder = Color(0x40FF4D5E);

  /// Fondo del overlay de una hoja inferior: `rgba(4,5,10,.68)`.
  static const Color sheetScrim = Color(0xAD04050A);

  /// Fondo translúcido de un chip de estado, a partir de su color.
  static Color tint(Color color, double opacity) =>
      color.withValues(alpha: opacity);
}
