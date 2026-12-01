import 'package:flutter/widgets.dart';

/// Un juego completo de colores de Melora (ADR-0045).
///
/// Cada campo vale por omisión el color de la paleta oscura, así que una paleta
/// nueva solo nombra lo que cambia. Los comentarios de cada token viven en
/// `AppColors`, que es por donde los lee el resto de la app.
@immutable
class AppPalette {
  const AppPalette({
    this.brightness = Brightness.dark,
    this.onAccent = const Color(0xFFF3F4FA),
    this.page = const Color(0xFF07080F),
    this.app = const Color(0xFF0A0B14),
    this.desktopChrome = const Color(0xFF0C0E1A),
    this.surface = const Color(0xFF131524),
    this.surfaceRaised = const Color(0xFF1C1F33),
    this.surfaceSunken = const Color(0xFF0F111E),
    this.textPrimary = const Color(0xFFF3F4FA),
    this.textStrong = const Color(0xFFE6E8F2),
    this.textSecondary = const Color(0xFFB7BBD0),
    this.textMuted = const Color(0xFF8E93AE),
    this.textFaint = const Color(0xFF6F748F),
    this.textDisabled = const Color(0xFF4E5372),
    this.blue = const Color(0xFF2E7BFF),
    this.blueLight = const Color(0xFF7FB0FF),
    this.blueNote = const Color(0xFF9CC2FF),
    this.violet = const Color(0xFF8B3DFF),
    this.violetLight = const Color(0xFFC08BFF),
    this.pink = const Color(0xFFFF2D87),
    this.pinkLight = const Color(0xFFFF7FB8),
    this.cyan = const Color(0xFF00C2FF),
    this.success = const Color(0xFF35D6A4),
    this.warning = const Color(0xFFFFB238),
    this.warningLight = const Color(0xFFFFC46B),
    this.error = const Color(0xFFFF4D5E),
    this.errorLight = const Color(0xFFFF8A95),
    this.errorSoft = const Color(0xFFFF6B7A),
    this.cardBorder = const Color(0x12FFFFFF),
    this.rowDivider = const Color(0x0DFFFFFF),
    this.ghostFill = const Color(0x0FFFFFFF),
    this.ghostFillStrong = const Color(0x12FFFFFF),
    this.ghostBorder = const Color(0x1AFFFFFF),
    this.progressTrack = const Color(0x17FFFFFF),
    this.toggleOff = const Color(0x24FFFFFF),
    this.coverDim = const Color(0x9E0A0B14),
    this.coverNowPlaying = const Color(0x8C0A0B14),
    this.retryFill = const Color(0xE6FF4D5E),
    this.destructiveFill = const Color(0x1AFF4D5E),
    this.destructiveBorder = const Color(0x40FF4D5E),
    this.dangerFill = const Color(0xFFE5384F),
    this.deleteBullet = const Color(0xFFFF5A72),
    this.deleteLabel = const Color(0xFFFF8FA0),
    this.failedLight = const Color(0xFFFF8FA0),
    this.modalBorder = const Color(0x17FFFFFF),
    this.modalShadow = const Color(0xF2000000),
    this.keepGreen = const Color(0xFF4ADE80),
    this.sheetScrim = const Color(0xAD04050A),
    this.chromeDivider = const Color(0x0DFFFFFF),
    this.sidebarSectionDivider = const Color(0x0FFFFFFF),
    this.playbackBarDivider = const Color(0x0FFFFFFF),
    this.playingFromCardBorder = const Color(0x0FFFFFFF),
    this.interactiveFillFaint = const Color(0x0DFFFFFF),
    this.interactiveFillSubtle = const Color(0x0AFFFFFF),
    this.interactiveFillHighlight = const Color(0x14FFFFFF),
    this.interactiveFillHover = const Color(0x1AFFFFFF),
    this.interactiveFillIntense = const Color(0x24FFFFFF),
    this.desktopProgressTrack = const Color(0x1AFFFFFF),
    this.factCardFill = const Color(0x0AFFFFFF),
    this.panelCardFill = const Color(0x08FFFFFF),
    this.rowMenuSurface = const Color(0xFF1B1E33),
    this.undoToastSurface = const Color(0xFF262A44),
    this.panelCardBorder = const Color(0x1FFFFFFF),
    this.toastBorder = const Color(0x14FFFFFF),
    this.elevationShadow = const Color(0xF2000000),
    this.overlayShadow = const Color(0xB3000000),
    this.playButtonGlow = const Color(0xE68B3DFF),
  });

  /// La paleta de hoy.
  static const AppPalette dark = AppPalette();

  /// Propuesta de paleta clara (M30, D-408.3) — **pendiente de aprobación**.
  ///
  /// Derivada de [dark] conservando los papeles y la identidad: el degradado
  /// azul→magenta no cambia de tono, sólo se oscurecen los acentos lo justo
  /// para que el texto sobre fondo claro mantenga contraste AA. Las veladuras
  /// blancas (`0x..FFFFFF`) pasan a negras, porque sobre claro una veladura
  /// blanca no se ve.
  ///
  /// Dos decisiones que se ven y conviene que el owner juzgue:
  /// - **Las carátulas se siguen velando en oscuro**, porque encima va texto
  ///   blanco y la imagen no cambia con el tema.
  /// - **El aviso de deshacer sigue siendo oscuro**, como la bandeja de
  ///   Material: un recuadro oscuro sobre fondo claro se lee mejor que otro
  ///   claro más.
  static const AppPalette light = AppPalette(
    brightness: Brightness.light,
    onAccent: Color(0xFFFFFFFF),
    page: Color(0xFFF6F7FB),
    app: Color(0xFFFFFFFF),
    desktopChrome: Color(0xFFF0F2F8),
    surface: Color(0xFFFFFFFF),
    surfaceRaised: Color(0xFFFFFFFF),
    surfaceSunken: Color(0xFFEDEFF6),
    textPrimary: Color(0xFF10121C),
    textStrong: Color(0xFF1B1E2B),
    textSecondary: Color(0xFF4A5068),
    textMuted: Color(0xFF666C85),
    textFaint: Color(0xFF7C8299),
    textDisabled: Color(0xFFA3A8BC),
    blue: Color(0xFF1B5FE0),
    blueLight: Color(0xFF4A86F0),
    blueNote: Color(0xFF2C6FE8),
    violet: Color(0xFF6D28D9),
    violetLight: Color(0xFF8B5CF6),
    pink: Color(0xFFD6186C),
    pinkLight: Color(0xFFE8559A),
    cyan: Color(0xFF0284A8),
    success: Color(0xFF0E8F63),
    warning: Color(0xFFA66A00),
    warningLight: Color(0xFFC98A1F),
    error: Color(0xFFD32030),
    errorLight: Color(0xFFE85560),
    errorSoft: Color(0xFFDE3B4A),
    cardBorder: Color(0x14000000),
    rowDivider: Color(0x0F000000),
    ghostFill: Color(0x0A000000),
    ghostFillStrong: Color(0x0F000000),
    ghostBorder: Color(0x1F000000),
    progressTrack: Color(0x1A000000),
    toggleOff: Color(0x29000000),
    coverDim: Color(0x8A0A0B14),
    coverNowPlaying: Color(0x7A0A0B14),
    retryFill: Color(0xE6D32030),
    destructiveFill: Color(0x14D32030),
    destructiveBorder: Color(0x4DD32030),
    dangerFill: Color(0xFFC62436),
    deleteBullet: Color(0xFFD32F45),
    deleteLabel: Color(0xFFB22A3C),
    failedLight: Color(0xFFB22A3C),
    modalBorder: Color(0x1A000000),
    modalShadow: Color(0x33000000),
    keepGreen: Color(0xFF11914F),
    sheetScrim: Color(0x66000000),
    chromeDivider: Color(0x0F000000),
    sidebarSectionDivider: Color(0x12000000),
    playbackBarDivider: Color(0x12000000),
    playingFromCardBorder: Color(0x12000000),
    interactiveFillFaint: Color(0x08000000),
    interactiveFillSubtle: Color(0x06000000),
    interactiveFillHighlight: Color(0x0F000000),
    interactiveFillHover: Color(0x14000000),
    interactiveFillIntense: Color(0x1F000000),
    desktopProgressTrack: Color(0x1F000000),
    factCardFill: Color(0x06000000),
    panelCardFill: Color(0x05000000),
    rowMenuSurface: Color(0xFFFFFFFF),
    undoToastSurface: Color(0xFF2A2E47),
    panelCardBorder: Color(0x1F000000),
    toastBorder: Color(0x14FFFFFF),
    elevationShadow: Color(0x29000000),
    overlayShadow: Color(0x1F000000),
    playButtonGlow: Color(0x666D28D9),
  );

  /// Claro u oscuro, para que `ThemeData` y `ColorScheme` lo hereden de la
  /// paleta en vez de estar fijados (M30 A2b).
  final Brightness brightness;

  /// Lo que se escribe **encima** de un acento (botón azul, relleno violeta).
  /// En oscuro es el texto normal; en claro tiene que ser blanco, porque el
  /// acento se oscurece para ganar contraste con el fondo.
  final Color onAccent;

  final Color page;
  final Color app;
  final Color desktopChrome;
  final Color surface;
  final Color surfaceRaised;
  final Color surfaceSunken;
  final Color textPrimary;
  final Color textStrong;
  final Color textSecondary;
  final Color textMuted;
  final Color textFaint;
  final Color textDisabled;
  final Color blue;
  final Color blueLight;
  final Color blueNote;
  final Color violet;
  final Color violetLight;
  final Color pink;
  final Color pinkLight;
  final Color cyan;
  final Color success;
  final Color warning;
  final Color warningLight;
  final Color error;
  final Color errorLight;
  final Color errorSoft;
  final Color cardBorder;
  final Color rowDivider;
  final Color ghostFill;
  final Color ghostFillStrong;
  final Color ghostBorder;
  final Color progressTrack;
  final Color toggleOff;
  final Color coverDim;
  final Color coverNowPlaying;
  final Color retryFill;
  final Color destructiveFill;
  final Color destructiveBorder;
  final Color dangerFill;
  final Color deleteBullet;
  final Color deleteLabel;
  final Color failedLight;
  final Color modalBorder;
  final Color modalShadow;
  final Color keepGreen;
  final Color sheetScrim;
  final Color chromeDivider;
  final Color sidebarSectionDivider;
  final Color playbackBarDivider;
  final Color playingFromCardBorder;
  final Color interactiveFillFaint;
  final Color interactiveFillSubtle;
  final Color interactiveFillHighlight;
  final Color interactiveFillHover;
  final Color interactiveFillIntense;
  final Color desktopProgressTrack;
  final Color factCardFill;
  final Color panelCardFill;
  final Color rowMenuSurface;
  final Color undoToastSurface;
  final Color panelCardBorder;
  final Color toastBorder;
  final Color elevationShadow;
  final Color overlayShadow;
  final Color playButtonGlow;
}
