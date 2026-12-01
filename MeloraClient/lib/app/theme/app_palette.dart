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
    this.ink = const Color(0xFFFFFFFF),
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
    this.heavyShadow = const Color(0xE6000000),
    this.playButtonGlow = const Color(0xE68B3DFF),
    this.splash = const Color(0xFF120A22),
  });

  /// La paleta de hoy.
  static const AppPalette dark = AppPalette();

  /// La paleta clara oficial (M30 A2c), generada por el owner en su proyecto de
  /// diseño: `docs/design/melora-claude-design/tema-claro/extraido/Melora App.dc.html`,
  /// líneas 17-24 (`.mel-root.mel-light`).
  ///
  /// Lo que viene **del diseño**: fondos (`--page`, `--bg`, `--surf`), los cinco
  /// textos (`--tx1..5`), los acentos legibles (`--blue`, `--violet`, `--green`,
  /// `--amber`, `--red`, `--pink`...), el velo de hoja (`--scrim`), las sombras
  /// (`--sh90`, `--sh95`) y la tinta de las veladuras (`--ink`).
  ///
  /// **El azul, el violeta, el rosa y el cian de marca NO cambian con el tema**:
  /// con ellos se construyen todos los degradados (`AppGradients`), y el diseño
  /// no los toca: su `--blue` oscuro es `#7FB0FF`, que aquí es `blueLight`, no
  /// `blue`. Lo que se oscurece para leerse sobre claro es `blueLight`,
  /// `violetLight`, `pinkLight`, etc.
  ///
  /// Lo que el diseño **no da** y se conserva de la propuesta anterior (hay que
  /// juzgarlo a ojo): `desktopChrome`, `surfaceSunken`, `textStrong`,
  /// `errorSoft`, `dangerFill`, `deleteBullet`, `deleteLabel`, `failedLight`,
  /// `keepGreen`, `blueNote`.
  ///
  /// Dos decisiones que se ven: las carátulas se siguen velando en oscuro (la
  /// imagen no cambia con el tema) y el aviso de deshacer sigue siendo oscuro.
  static const AppPalette light = AppPalette(
    brightness: Brightness.light,
    ink: Color(0xFF161832),
    onAccent: Color(0xFFFFFFFF),
    page: Color(0xFFE7EAF3),
    app: Color(0xFFF6F7FB),
    desktopChrome: Color(0xFFF0F2F8),
    surface: Color(0xFFFFFFFF),
    surfaceRaised: Color(0xFFFFFFFF),
    surfaceSunken: Color(0xFFEDEFF6),
    textPrimary: Color(0xFF12142A),
    textStrong: Color(0xFF1B1E2B),
    textSecondary: Color(0xFF383D5C),
    textMuted: Color(0xFF525774),
    textFaint: Color(0xFF5F647D),
    textDisabled: Color(0xFF7C8199),
    blueLight: Color(0xFF1C5DD6),
    blueNote: Color(0xFF1C5DD6),
    violetLight: Color(0xFF7131D6),
    pinkLight: Color(0xFFBD115C),
    success: Color(0xFF0A7F5D),
    warning: Color(0xFF975600),
    warningLight: Color(0xFF955800),
    error: Color(0xFFCC2436),
    errorLight: Color(0xFFBF2334),
    errorSoft: Color(0xFFDE3B4A),
    cardBorder: Color(0x12161832),
    rowDivider: Color(0x0D161832),
    ghostFill: Color(0x0F161832),
    ghostFillStrong: Color(0x12161832),
    ghostBorder: Color(0x1A161832),
    progressTrack: Color(0x17161832),
    toggleOff: Color(0x24161832),
    retryFill: Color(0xE6CC2436),
    destructiveFill: Color(0x1ACC2436),
    destructiveBorder: Color(0x40CC2436),
    dangerFill: Color(0xFFC62436),
    deleteBullet: Color(0xFFD32F45),
    deleteLabel: Color(0xFFB22A3C),
    failedLight: Color(0xFFB22A3C),
    modalBorder: Color(0x17161832),
    modalShadow: Color(0x52262A58),
    keepGreen: Color(0xFF11914F),
    sheetScrim: Color(0x6B121428),
    chromeDivider: Color(0x0D161832),
    sidebarSectionDivider: Color(0x0F161832),
    playbackBarDivider: Color(0x0F161832),
    playingFromCardBorder: Color(0x0F161832),
    interactiveFillFaint: Color(0x0D161832),
    interactiveFillSubtle: Color(0x0A161832),
    interactiveFillHighlight: Color(0x14161832),
    interactiveFillHover: Color(0x1A161832),
    interactiveFillIntense: Color(0x24161832),
    desktopProgressTrack: Color(0x1A161832),
    factCardFill: Color(0x0A161832),
    panelCardFill: Color(0x08161832),
    rowMenuSurface: Color(0xFFFFFFFF),
    panelCardBorder: Color(0x1F161832),
    toastBorder: Color(0x14161832),
    elevationShadow: Color(0x52262A58),
    overlayShadow: Color(0x47262A58),
    heavyShadow: Color(0x47262A58),
    playButtonGlow: Color(0x668B3DFF),
    splash: Color(0xFFEEE5FF),
  );

  /// Claro u oscuro, para que `ThemeData` y `ColorScheme` lo hereden de la
  /// paleta en vez de estar fijados (M30 A2b).
  final Brightness brightness;

  /// Tinta con la que se construyen las veladuras por alfa (`--ink` del
  /// diseño): blanco en oscuro, azul noche en claro. Solo importa su RGB.
  final Color ink;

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

  /// Velo del panel flotante: negro al 70% en oscuro. El diseño no define un
  /// `--sh70`; en claro se usa la sombra más suave que sí define (`--sh90`),
  /// que mantiene el orden 70% < 90% < 95% entre las tres.
  final Color overlayShadow;

  /// `--sh90` del diseño: negro al 90% en oscuro, `rgba(38,42,88,.28)` en claro.
  /// Sombra de las portadas de tarjeta (álbum, lista) y de la ficha de inicio.
  final Color heavyShadow;
  final Color playButtonGlow;

  /// `--splash` del diseño: el tono medio del degradado de la pantalla de
  /// arranque.
  final Color splash;
}
