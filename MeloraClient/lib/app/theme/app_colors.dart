import 'package:flutter/widgets.dart';

import '../../domain/track.dart';
import 'app_palette.dart';

/// Paleta de color única de Melora, tomada de `ui-map.md` §4
/// (ver `docs/specifications/m0-client-architecture.md` §4).
///
/// Ningún widget declara un color literal: todo color visible en la app
/// sale de aquí.
///
/// Cada token se resuelve contra la paleta activa (ADR-0045), así que **no son
/// constantes de compilación**: no pueden ir dentro de una expresión `const` ni
/// guardarse en un `static final`, que congelaría la paleta del primer uso.
/// Solo [activate] escribe la paleta, y solo lo llaman `ThemeScope` y el
/// ayudante de pruebas.
abstract final class AppColors {
  AppColors._();

  static AppPalette _active = AppPalette.dark;

  /// Paleta con la que se pinta ahora mismo.
  static AppPalette get active => _active;

  static void activate(AppPalette palette) => _active = palette;

  // Fondos.
  static Color get page => _active.page;
  static Color get app => _active.app;
  static Color get desktopChrome => _active.desktopChrome;
  static Color get surface => _active.surface;
  static Color get surfaceRaised => _active.surfaceRaised;
  static Color get surfaceSunken => _active.surfaceSunken;

  // Texto.
  static Color get textPrimary => _active.textPrimary;
  static Color get textStrong => _active.textStrong;

  /// Texto o icono pintado sobre un degradado de marca o un acento sólido.
  static Color get onAccent => _active.onAccent;

  static Color get textSecondary => _active.textSecondary;
  static Color get textMuted => _active.textMuted;
  static Color get textFaint => _active.textFaint;
  static Color get textDisabled => _active.textDisabled;

  // Acentos (tono principal y tono claro).
  static Color get blue => _active.blue;
  static Color get blueLight => _active.blueLight;

  /// Texto de `.note.info` del prototipo, un punto más claro que `blueLight`.
  static Color get blueNote => _active.blueNote;
  static Color get violet => _active.violet;
  static Color get violetLight => _active.violetLight;
  static Color get pink => _active.pink;
  static Color get pinkLight => _active.pinkLight;
  static Color get cyan => _active.cyan;

  // Semántica.
  static Color get success => _active.success;
  static Color get warning => _active.warning;
  static Color get warningLight => _active.warningLight;
  static Color get error => _active.error;
  static Color get errorLight => _active.errorLight;
  static Color get errorSoft => _active.errorSoft;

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
  static Color get cardBorder => _active.cardBorder;

  /// Separador entre filas de una tarjeta: `rgba(255,255,255,.05)`.
  static Color get rowDivider => _active.rowDivider;

  /// Relleno de botón fantasma y de botón circular: `rgba(255,255,255,.06)`.
  static Color get ghostFill => _active.ghostFill;

  /// Relleno un punto más visible: `rgba(255,255,255,.07)`.
  static Color get ghostFillStrong => _active.ghostFillStrong;

  /// Borde de botón fantasma: `rgba(255,255,255,.1)`.
  static Color get ghostBorder => _active.ghostBorder;

  /// Pista vacía de una barra de progreso: `rgba(255,255,255,.09)`.
  static Color get progressTrack => _active.progressTrack;

  /// Interruptor apagado: `rgba(255,255,255,.14)`.
  static Color get toggleOff => _active.toggleOff;

  /// Velo sobre una portada apagada (no disponible o fallida).
  static Color get coverDim => _active.coverDim;

  /// Velo sobre la portada que está sonando, bajo el ecualizador.
  static Color get coverNowPlaying => _active.coverNowPlaying;

  /// Fondo del botón "Try again": `rgba(255,77,94,.9)`.
  static Color get retryFill => _active.retryFill;

  /// Fondo de la píldora destructiva de Ajustes: `rgba(255,77,94,.1)`.
  static Color get destructiveFill => _active.destructiveFill;

  /// Borde de la píldora destructiva de Ajustes: `rgba(255,77,94,.25)`.
  static Color get destructiveBorder => _active.destructiveBorder;

  /// Botón de borrado de la confirmación de «Delete user» (`.btn.danger`).
  static Color get dangerFill => _active.dangerFill;

  /// Viñeta de «Will be deleted» (`.ul.del li::marker`).
  static Color get deleteBullet => _active.deleteBullet;

  /// Etiqueta «Will be deleted» (`#FF8FA0` en 07 / D07).
  static Color get deleteLabel => _active.deleteLabel;

  /// Cifra «Failed» de la cola de descargas (`#FF8FA0` en 01 / D01).
  static Color get failedLight => _active.failedLight;

  /// Borde del `.modal` de D07 (`rgba(255,255,255,.09)`).
  static Color get modalBorder => _active.modalBorder;

  /// Sombra del `.modal` de D07 (`rgba(0,0,0,.95)`).
  static Color get modalShadow => _active.modalShadow;

  /// Título y viñeta de «Will be kept» (`.ul.keep li::marker`).
  static Color get keepGreen => _active.keepGreen;

  /// Fondo del overlay de una hoja inferior: `rgba(4,5,10,.68)`.
  static Color get sheetScrim => _active.sheetScrim;

  /// Veladura de la tinta de la paleta (`rgba(var(--ink), alpha)` del diseño):
  /// blanca en oscuro, azul noche en claro. [alpha] es el canal 0-255 tal como
  /// se escribe en `0x14FFFFFF`, para pasar de un literal a esto sin cambiar el
  /// valor en oscuro.
  static Color veil(int alpha) => _active.ink.withAlpha(alpha);

  /// Fondo translúcido de un chip de estado, a partir de su color.
  static Color tint(Color color, double opacity) =>
      color.withValues(alpha: opacity);

  // -------------------------------------------------------------------------
  // Cromo de escritorio (`desktop_shell.dart`, D:L26-117 y D:L665-797).
  //
  // El prototipo dibuja el chasis de escritorio con una escala fina de blanco
  // translúcido (`style-hover`) que no existía en el móvil. Cada parada de la
  // escala tiene su propio token aunque el valor coincida con uno de arriba,
  // porque la intención (línea estructural, relleno en reposo, relleno al
  // pasar el ratón…) es otra: así se puede mover una sin arrastrar la otra.
  // -------------------------------------------------------------------------

  /// Borde entre las regiones fijas del chasis de escritorio: debajo de la
  /// barra de título, a la derecha del sidebar, a la izquierda del panel
  /// derecho (D:L30, L62, L666): `rgba(255,255,255,.05)`.
  static Color get chromeDivider => _active.chromeDivider;

  /// Separador entre la lista de navegación y "Your playlists" del sidebar
  /// (D:L80): `rgba(255,255,255,.06)`.
  static Color get sidebarSectionDivider => _active.sidebarSectionDivider;

  /// Borde superior de la barra de reproducción de escritorio (D:L763), un
  /// punto más marcado que [chromeDivider]: `rgba(255,255,255,.06)`.
  static Color get playbackBarDivider => _active.playbackBarDivider;

  /// Borde de la tarjeta "Playing from" de la cola de escritorio (D:L748):
  /// `rgba(255,255,255,.06)`.
  static Color get playingFromCardBorder => _active.playingFromCardBorder;

  /// Relleno en reposo de una fila o control pequeño de escritorio antes de
  /// pasar el ratón, más tenue que [ghostFill]: `rgba(255,255,255,.05)`.
  static Color get interactiveFillFaint => _active.interactiveFillFaint;

  /// Relleno apenas visible de una pestaña o botón al pasar el ratón, entre
  /// [interactiveFillFaint] y [interactiveFillHighlight]:
  /// `rgba(255,255,255,.04)`.
  static Color get interactiveFillSubtle => _active.interactiveFillSubtle;

  /// Relleno de una pestaña activa o de un control al pasar el ratón, un
  /// escalón por encima de [ghostFillStrong]: `rgba(255,255,255,.08)`.
  static Color get interactiveFillHighlight => _active.interactiveFillHighlight;

  /// Relleno de un botón fantasma al pasar el ratón, el mismo valor que
  /// [ghostBorder] pero como relleno en vez de borde: `rgba(255,255,255,.1)`.
  static Color get interactiveFillHover => _active.interactiveFillHover;

  /// Relleno del botón de limpiar la búsqueda de escritorio al pasar el
  /// ratón, el mismo valor que [toggleOff] pero como relleno de botón:
  /// `rgba(255,255,255,.14)`.
  static Color get interactiveFillIntense => _active.interactiveFillIntense;

  /// Pista vacía de la barra de progreso y de volumen de escritorio
  /// (D:L783): `rgba(255,255,255,.1)`. Un punto más marcada que
  /// [progressTrack], que es la del móvil.
  static Color get desktopProgressTrack => _active.desktopProgressTrack;

  /// Fondo de la ficha técnica de "Now playing" en el panel derecho
  /// (D:L688): `rgba(255,255,255,.04)`.
  static Color get factCardFill => _active.factCardFill;

  /// Fondo de una tarjeta informativa del panel derecho: la cola vacía
  /// (D:L722) y la tarjeta "Playing from" (D:L748): `rgba(255,255,255,.03)`.
  static Color get panelCardFill => _active.panelCardFill;

  /// Menú de fila de «Duplicates» (`.menu` de `docs/design/m24d-mobile.html`).
  static Color get rowMenuSurface => _active.rowMenuSurface;

  /// Aviso con «Undo» de «Duplicates» (`.toast` de `m24d-mobile.html`).
  static Color get undoToastSurface => _active.undoToastSurface;

  /// Borde de la tarjeta de cola vacía (D:L722): `rgba(255,255,255,.12)`.
  static Color get panelCardBorder => _active.panelCardBorder;

  /// Borde del toast de escritorio (D:L830), el mismo valor que
  /// [interactiveFillHighlight] pero como borde: `rgba(255,255,255,.08)`.
  static Color get toastBorder => _active.toastBorder;

  /// Sombra de un elemento elevado sobre el fondo: la portada de "Now
  /// playing" (D:L688) y el toast (D:L830): `rgba(0,0,0,.95)`.
  static Color get elevationShadow => _active.elevationShadow;

  /// Sombra del panel derecho cuando flota sobre el contenido en vez de
  /// compartir la fila con él (densidad `compact`/`medium`): `rgba(0,0,0,.7)`.
  static Color get overlayShadow => _active.overlayShadow;

  /// `--sh90`: sombra de las portadas de tarjeta, `rgba(0,0,0,.9)` en oscuro.
  static Color get heavyShadow => _active.heavyShadow;

  /// Resplandor violeta del botón de play grande de escritorio (D:L776):
  /// violeta al 90%, `rgba(139,61,255,.9)`.
  static Color get playButtonGlow => _active.playButtonGlow;

  /// `--splash` del diseño: tono medio del degradado de la pantalla de
  /// arranque (`#120A22` en oscuro, `#EEE5FF` en claro).
  static Color get splash => _active.splash;
}
