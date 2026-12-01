import 'package:flutter/widgets.dart';

import 'app_colors.dart';
import 'melora_shell.dart';

/// Escala tipográfica de Melora, copiada del prototipo
/// (`Melora UI-UX Design/Melora App.dc.html`).
///
/// Cada estilo lleva el tamaño, peso, interlineado y tracking exactos del HTML.
/// El prototipo escribe el tracking en píxeles (`letter-spacing:-.9px`), que en
/// Flutter es directamente `letterSpacing`.
///
/// La fuente es Plus Jakarta Sans, empaquetada en `assets/fonts/` (SIL OFL 1.1,
/// aprobada por el owner el 2026-09-21). Ningún otro fichero de la app declara
/// `fontFamily`.
///
/// Los estilos son getters y no constantes porque llevan color, y el color se
/// resuelve contra la paleta activa (ADR-0045).
abstract final class AppTypography {
  AppTypography._();

  static const String fontFamily = 'PlusJakartaSans';

  static const List<FontFeature> _tabular = <FontFeature>[
    FontFeature.tabularFigures(),
  ];

  // -------------------------------------------------------------------------
  // Títulos.
  // -------------------------------------------------------------------------

  /// Título de las pantallas de acceso: "Connect to your server", "Welcome
  /// back" (M:L62, L101).
  static TextStyle get display => TextStyle(
    fontFamily: fontFamily,
    fontSize: 30,
    height: 1.15,
    fontWeight: FontWeight.w800,
    letterSpacing: -1,
    color: AppColors.textPrimary,
  );

  static TextStyle get _screenTitleMobile => TextStyle(
    fontFamily: fontFamily,
    fontSize: 25,
    height: 1.15,
    fontWeight: FontWeight.w800,
    letterSpacing: -0.9,
    color: AppColors.textPrimary,
  );

  static TextStyle get _screenTitleDesktop => TextStyle(
    fontFamily: fontFamily,
    fontSize: 29,
    height: 1.15,
    fontWeight: FontWeight.w800,
    letterSpacing: -1,
    color: AppColors.textPrimary,
  );

  /// Título de una pestaña: Home, Search, Downloads, Your library (25 px en
  /// móvil).
  static TextStyle screenTitle(MeloraShell shell) => switch (shell) {
    MeloraShell.mobile => _screenTitleMobile,
    MeloraShell.desktop => _screenTitleDesktop,
  };

  /// Título de una pantalla con botón atrás: Settings, Liked songs, Last.fm
  /// (M:L433, L624, L659).
  static TextStyle get pageTitle => TextStyle(
    fontFamily: fontFamily,
    fontSize: 23,
    fontWeight: FontWeight.w800,
    letterSpacing: -0.8,
    color: AppColors.textPrimary,
  );

  /// Título de una subvista de perfil o administración (M:L526).
  static TextStyle get subTitle => TextStyle(
    fontFamily: fontFamily,
    fontSize: 21,
    height: 1.2,
    fontWeight: FontWeight.w800,
    letterSpacing: -0.7,
    color: AppColors.textPrimary,
  );

  /// Título del hero de detalle y del reproductor (24 px).
  static TextStyle get heroTitle => TextStyle(
    fontFamily: fontFamily,
    fontSize: 24,
    height: 1.12,
    fontWeight: FontWeight.w800,
    letterSpacing: -1,
    color: AppColors.textPrimary,
  );

  /// Hero de desktop (46 px). No tiene equivalente móvil.
  static TextStyle get heroDesktop => TextStyle(
    fontFamily: fontFamily,
    fontSize: 46,
    fontWeight: FontWeight.w800,
    letterSpacing: -1.6,
    color: AppColors.textPrimary,
  );

  /// Título de página de escritorio: el saludo de Home, Search, Downloads,
  /// Your library (D:L117, 30 px).
  static TextStyle get desktopPageTitle => TextStyle(
    fontFamily: fontFamily,
    fontSize: 30,
    height: 1.15,
    fontWeight: FontWeight.w800,
    letterSpacing: -1.1,
    color: AppColors.textPrimary,
  );

  /// Encabezado de sección de escritorio: "Made for you", "Quick picks"
  /// (D:L136, 19 px).
  static TextStyle get desktopSectionTitle => TextStyle(
    fontFamily: fontFamily,
    fontSize: 19,
    fontWeight: FontWeight.w700,
    letterSpacing: -0.5,
    color: AppColors.textPrimary,
  );

  /// Encabezado de sección: "Recently played", "Made for you" (M:L140).
  static TextStyle get sectionTitle => TextStyle(
    fontFamily: fontFamily,
    fontSize: 16.5,
    fontWeight: FontWeight.w700,
    letterSpacing: -0.3,
    color: AppColors.textPrimary,
  );

  /// Encabezado de sección de Búsqueda: "Recent searches", "Browse".
  static TextStyle get sectionTitleSmall => TextStyle(
    fontFamily: fontFamily,
    fontSize: 15.5,
    fontWeight: FontWeight.w700,
    color: AppColors.textPrimary,
  );

  /// Título de una tarjeta de mix (22 px, blanco).
  static TextStyle get mixTitle => TextStyle(
    fontFamily: fontFamily,
    fontSize: 22,
    height: 1.15,
    fontWeight: FontWeight.w800,
    letterSpacing: -0.7,
    color: AppColors.textPrimary,
  );

  /// Título de una hoja inferior y de un estado vacío (19 px).
  static TextStyle get sheetTitle => TextStyle(
    fontFamily: fontFamily,
    fontSize: 19,
    fontWeight: FontWeight.w800,
    letterSpacing: -0.5,
    color: AppColors.textPrimary,
  );

  // -------------------------------------------------------------------------
  // Rótulos en mayúsculas.
  // -------------------------------------------------------------------------

  /// Etiqueta de campo de formulario: "SERVER URL", "USERNAME" (M:L66).
  static TextStyle get fieldLabel => TextStyle(
    fontFamily: fontFamily,
    fontSize: 11.5,
    fontWeight: FontWeight.w700,
    letterSpacing: 1.4,
    color: AppColors.textFaint,
  );

  /// Rótulo de grupo: "PLAYBACK", "NOW PLAYING", "NEXT UP" (M:L628, L771).
  static TextStyle get overline => TextStyle(
    fontFamily: fontFamily,
    fontSize: 12,
    fontWeight: FontWeight.w700,
    letterSpacing: 1.2,
    color: AppColors.textFaint,
  );

  /// Rótulo con color de estado: grupos de Descargas y secciones de
  /// resultados de búsqueda (M:L265, L308).
  static TextStyle get stateOverline => TextStyle(
    fontFamily: fontFamily,
    fontSize: 12.5,
    fontWeight: FontWeight.w700,
    letterSpacing: 1.1,
    color: AppColors.textFaint,
  );

  /// Tipo de elemento en el hero de detalle: "ALBUM", "ARTIST" (M:L334).
  static TextStyle get heroKicker => TextStyle(
    fontFamily: fontFamily,
    fontSize: 10.5,
    fontWeight: FontWeight.w700,
    letterSpacing: 1.5,
    color: AppColors.textSecondary,
  );

  /// Tagline del splash (M:L48).
  static TextStyle get tagline => TextStyle(
    fontFamily: fontFamily,
    fontSize: 11,
    fontWeight: FontWeight.w600,
    letterSpacing: 4.6,
    color: AppColors.textMuted,
  );

  /// Insignia pequeña en mayúsculas: "ADMIN", "NEW", la de un mix.
  static TextStyle get badge => TextStyle(
    fontFamily: fontFamily,
    fontSize: 10,
    fontWeight: FontWeight.w800,
    letterSpacing: 1.1,
    color: AppColors.textPrimary,
  );

  // -------------------------------------------------------------------------
  // Filas y tarjetas.
  // -------------------------------------------------------------------------

  /// Título de una fila de pista (`TrackRow.dc.html`).
  static TextStyle get rowTitle => TextStyle(
    fontFamily: fontFamily,
    fontSize: 15,
    height: 1.25,
    fontWeight: FontWeight.w600,
    color: AppColors.textPrimary,
  );

  /// Segunda línea de una fila: artista y estado.
  static TextStyle get rowSubtitle => TextStyle(
    fontFamily: fontFamily,
    fontSize: 12.5,
    height: 1.3,
    fontWeight: FontWeight.w500,
    color: AppColors.textMuted,
  );

  /// Etiqueta de estado dentro de una fila (mismo tamaño, más peso).
  static TextStyle get statusLabel => TextStyle(
    fontFamily: fontFamily,
    fontSize: 12.5,
    height: 1.3,
    fontWeight: FontWeight.w600,
    color: AppColors.textMuted,
  );

  /// Valor a la derecha de una fila: duración, porcentaje o posición en cola.
  static TextStyle get rowTrailing => TextStyle(
    fontFamily: fontFamily,
    fontSize: 12.5,
    fontWeight: FontWeight.w600,
    color: AppColors.textFaint,
    fontFeatures: _tabular,
  );

  /// Línea de datos de una descarga: MB, MB/s y ETA.
  static TextStyle get downloadMeta => TextStyle(
    fontFamily: fontFamily,
    fontSize: 11,
    fontWeight: FontWeight.w500,
    letterSpacing: 0.1,
    color: AppColors.textFaint,
  );

  /// Título de una fila de ajustes o de biblioteca (14,5 px).
  static TextStyle get listTitle => TextStyle(
    fontFamily: fontFamily,
    fontSize: 14.5,
    fontWeight: FontWeight.w600,
    color: AppColors.textPrimary,
  );

  /// Segunda línea de una fila de ajustes (12 px).
  static TextStyle get listSubtitle => TextStyle(
    fontFamily: fontFamily,
    fontSize: 12,
    height: 1.4,
    fontWeight: FontWeight.w500,
    color: AppColors.textMuted,
  );

  /// Valor azul a la derecha de una fila de ajustes: "English", "Automatic".
  static TextStyle get listValue => TextStyle(
    fontFamily: fontFamily,
    fontSize: 12.5,
    fontWeight: FontWeight.w600,
    color: AppColors.blueLight,
  );

  /// Título bajo una portada de carrusel (13,5 px).
  static TextStyle get cardTitle => TextStyle(
    fontFamily: fontFamily,
    fontSize: 13.5,
    height: 1.3,
    fontWeight: FontWeight.w700,
    color: AppColors.textPrimary,
  );

  /// Subtítulo bajo una portada de carrusel (12 px).
  static TextStyle get cardSubtitle => TextStyle(
    fontFamily: fontFamily,
    fontSize: 12,
    fontWeight: FontWeight.w500,
    color: AppColors.textMuted,
  );

  /// Iniciales sobre una portada. El tamaño lo pone quien la pinta.
  static const TextStyle coverInitials = TextStyle(
    fontFamily: fontFamily,
    fontWeight: FontWeight.w800,
    color: Color(0xF0FFFFFF),
  );

  // -------------------------------------------------------------------------
  // Texto corrido.
  // -------------------------------------------------------------------------

  /// Texto explicativo principal (15 px, M:L63).
  static TextStyle get lead => TextStyle(
    fontFamily: fontFamily,
    fontSize: 15,
    height: 1.55,
    fontWeight: FontWeight.w500,
    color: AppColors.textMuted,
  );

  /// Texto explicativo de un estado vacío o una tarjeta (13,5 px).
  static TextStyle get body => TextStyle(
    fontFamily: fontFamily,
    fontSize: 13.5,
    height: 1.55,
    fontWeight: FontWeight.w500,
    color: AppColors.textMuted,
  );

  /// Nota pequeña (12,5 px).
  static TextStyle get caption => TextStyle(
    fontFamily: fontFamily,
    fontSize: 12.5,
    height: 1.55,
    fontWeight: FontWeight.w500,
    color: AppColors.textMuted,
  );

  // -------------------------------------------------------------------------
  // Controles.
  // -------------------------------------------------------------------------

  /// Botón grande de acceso (15,5 px).
  static TextStyle get buttonLarge => TextStyle(
    fontFamily: fontFamily,
    fontSize: 15.5,
    fontWeight: FontWeight.w700,
    color: AppColors.textPrimary,
  );

  /// Botón estándar (14,5 px): Play, Connect Last.fm.
  static TextStyle get button => TextStyle(
    fontFamily: fontFamily,
    fontSize: 14.5,
    fontWeight: FontWeight.w700,
    color: AppColors.textPrimary,
  );

  /// Botón pequeño en píldora: "Download", "Try again", "Open", "Clear".
  static TextStyle get buttonSmall => TextStyle(
    fontFamily: fontFamily,
    fontSize: 12.5,
    fontWeight: FontWeight.w700,
    letterSpacing: 0.2,
    color: AppColors.textPrimary,
  );

  /// Chip de filtro (12,5 px).
  static TextStyle get chip => TextStyle(
    fontFamily: fontFamily,
    fontSize: 12.5,
    fontWeight: FontWeight.w600,
    color: AppColors.textSecondary,
  );

  /// Etiqueta de la barra de navegación (10,5 px).
  static TextStyle get navLabel => TextStyle(
    fontFamily: fontFamily,
    fontSize: 10.5,
    fontWeight: FontWeight.w600,
    letterSpacing: 0.1,
    color: AppColors.textFaint,
  );

  /// Cifras de tiempo del reproductor, con números tabulares.
  static TextStyle get timecode => TextStyle(
    fontFamily: fontFamily,
    fontSize: 12,
    fontWeight: FontWeight.w600,
    color: AppColors.textMuted,
    fontFeatures: _tabular,
  );
}
