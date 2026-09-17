/// Espaciados, radios, alturas de componentes y duraciones de animación
/// únicos de Melora (`m0-client-architecture.md` §4).
///
/// Ningún widget declara un tamaño o radio literal: todo sale de aquí.
abstract final class AppSpacing {
  AppSpacing._();

  // Escala de espaciado.
  static const double xs = 4;
  static const double sm = 8;
  static const double md = 12;
  static const double lg = 16;
  static const double xl = 24;
  static const double xxl = 32;
  static const double xxxl = 48;

  // Radios.
  static const double radiusPill = 99;

  /// Radio de tarjeta en móvil, extremo pequeño del rango 16-22.
  static const double radiusCardMobileSmall = 16;

  /// Radio de tarjeta en móvil, extremo grande del rango 16-22.
  static const double radiusCardMobileLarge = 22;

  /// Radio de tarjeta en desktop, extremo pequeño del rango 12-16.
  static const double radiusCardDesktopSmall = 12;

  /// Radio de tarjeta en desktop, extremo grande del rango 12-16.
  static const double radiusCardDesktopLarge = 16;

  static const double radiusRowMobile = 14;

  /// Radio de fila en desktop, extremo pequeño del rango 10-11.
  static const double radiusRowDesktopSmall = 10;

  /// Radio de fila en desktop, extremo grande del rango 10-11.
  static const double radiusRowDesktopLarge = 11;

  // Alturas y anchos de componentes conocidos.
  //
  // Nota: la especificación solo fija valores exactos para sidebar, panel
  // derecho y hero. El resto (mini-player, bottom nav, barra de
  // reproducción) son valores razonables sujetos a validación del owner
  // durante el Owner Test Package.
  static const double miniPlayerHeight = 64;
  static const double bottomNavHeight = 64;
  static const double sidebarWidth = 250;
  static const double rightPanelWidth = 312;
  static const double playbackBarHeight = 88;
  static const double playerArtworkSize = 280;
  static const double playerPlayButtonSize = 72;
  static const double profileAvatarSize = 72;
  static const double heroHeightMobile = 128;
  static const double heroHeightDesktop = 196;

  // Duraciones de animación.
  static const Duration splashDuration = Duration(milliseconds: 2200);

  /// Bloque B6a: retardo simulado del envío de `LoginScreen`. `signIn` es
  /// síncrono (mock, sin red real); este retardo solo existe para que el
  /// estado de carga del botón sea visible en vez de instantáneo.
  static const Duration loginSubmitSimulatedDelay = Duration(
    milliseconds: 500,
  );

  // Bloque B4a: primitivas del design system. Tokens usados por los
  // widgets de `lib/ui/`; se añaden aquí en vez de dejar un literal en el
  // widget (`m0-client-architecture.md` §11).

  /// Grosor por defecto de un separador (`Divider`) dentro de una tarjeta.
  static const double dividerThickness = 1;

  /// Diámetro del punto de color de `StateChip` en su presentación móvil.
  static const double stateDotSize = 6;

  // Barras del ecualizador de "reproduciendo ahora".
  static const double equalizerBarWidth = 3;
  static const double equalizerBarGap = 3;
  static const double equalizerBarMinHeight = 4;
  static const double equalizerBarMaxHeight = 14;
  static const Duration equalizerAnimationDuration = Duration(
    milliseconds: 600,
  );

  // Botones (`primary_button.dart`, `ghost_button.dart`,
  // `destructive_button.dart`).
  static const double buttonHeight = 48;
  static const double loadingIndicatorStrokeWidth = 2;
  static const double buttonLoadingIndicatorSize = 18;

  // `ArtworkImage`: indicador de carga discreto y tamaño de las iniciales
  // de respaldo, ambos relativos al tamaño solicitado por quien la usa.
  static const double artworkLoadingIndicatorSizeFactor = 0.35;
  static const double artworkFallbackInitialsSizeFactor = 0.38;

  // `MeloraToggle`: interruptor 44×26 del diseño.
  static const double toggleWidth = 44;
  static const double toggleHeight = 26;
  static const double togglePadding = 3;
  static const double toggleThumbSize = 20;
  static const Duration toggleAnimationDuration = Duration(milliseconds: 150);

  // Estados transversales (`empty_state.dart`, `error_state.dart`,
  // `loading_state.dart`, `restricted_state.dart`).
  static const double stateIconTileSize = 64;
  static const double stateIconSize = 28;
  static const double skeletonLineHeight = 12;
  static const double skeletonShortLineWidthFactor = 0.6;
  static const Duration skeletonPulseDuration = Duration(milliseconds: 900);

  // Bloque B4b: filas de pista y tarjetas.

  /// Lado de la carátula de `TrackRow` (fila compacta de móvil), fijado
  /// explícitamente por la especificación en 48 px.
  static const double trackRowArtworkSize = 48;

  // Anchos de columna de `TrackTableRow` / `TrackTableHeader` (desktop).
  // La especificación fija las columnas (`#`, Title, Album, State, Time,
  // acción, ♥, ✕) pero no sus anchos exactos en píxeles: estos valores son
  // una estimación razonable sujeta a validación del owner, igual que el
  // resto de medidas de componentes conocidos de más arriba.
  static const double trackTableIndexColumnWidth = 32;
  static const double trackTableDurationColumnWidth = 56;
  static const double trackTableActionColumnWidth = 40;
  static const double trackTableIconColumnWidth = 32;

  /// Lado por defecto de `AlbumCard` (y de la variante en rejilla de
  /// `PlaylistCard`) en móvil: punto medio del rango 126-150 px de la
  /// especificación. Quien la use en una rejilla concreta puede pasar otro
  /// valor dentro de ese rango.
  static const double albumCardSizeMobileDefault = 138;

  /// Diámetro de `ArtistCard`, fijado explícitamente por la especificación:
  /// 96 px en móvil, 108 px en desktop.
  static const double artistCardDiameterMobile = 96;
  static const double artistCardDiameterDesktop = 108;

  /// Tamaño de `MixCard`. Móvil (212×238) y el alto de desktop (216) están
  /// fijados por la especificación; el ancho de desktop no se fija ahí, así
  /// que `mixCardWidthDesktop` es una estimación razonable sujeta a
  /// validación del owner.
  static const double mixCardWidthMobile = 212;
  static const double mixCardHeightMobile = 238;
  static const double mixCardHeightDesktop = 216;
  static const double mixCardWidthDesktop = 240;

  /// Alto de la variante de ítem de lista de `PlaylistCard` (sidebar de
  /// desktop) y lado de su carátula, más pequeña que la de la rejilla.
  /// Valores razonables sujetos a validación del owner.
  static const double playlistListItemHeight = 56;
  static const double playlistListItemArtworkSize = 40;

  /// Alto (y lado de la carátula cuadrada) de `QuickShortcutCard`, el
  /// acceso rápido horizontal de desktop. Valor razonable sujeto a
  /// validación del owner.
  static const double quickShortcutHeight = 56;

  // Bloque B5: cortes de ancho de desktop (`D-22`), únicos de todo el
  // proyecto. `LayoutResolver` es el único fichero que los lee.
  //
  // <1100          -> sidebar compacto a iconos (implica también overlay).
  // 1100-1279      -> panel derecho como overlay, sidebar completo.
  // >=1280         -> layout completo.
  static const double desktopCompactBreakpoint = 1100;
  static const double desktopFullBreakpoint = 1280;

  /// Tamaño mínimo de ventana de escritorio exigido por la especificación.
  /// Documentado aquí aunque M0 no pueda imponerlo desde Dart (se aplica,
  /// si es posible, en `windows/runner/main.cpp`).
  static const double desktopMinWidth = 960;
  static const double desktopMinHeight = 600;

  /// Ancho del sidebar compacto (solo iconos), por debajo de
  /// [desktopCompactBreakpoint]. Valor razonable sujeto a validación del
  /// owner: la especificación exige el corte pero no fija este ancho.
  static const double sidebarCompactWidth = 72;

  // ---------------------------------------------------------------------
  // Bloque B6b: Home y Search de móvil.
  // ---------------------------------------------------------------------

  /// Alto de una fila horizontal de accesos con `AlbumCard`/`PlaylistCard`
  /// (Recently played, Your playlists, biblioteca no personalizada de
  /// warming up): la carátula cuadrada por defecto más el hueco de dos
  /// líneas de texto (título y subtítulo). Valor razonable sujeto a
  /// validación del owner, igual que el resto de alturas de fila estimadas
  /// de este fichero.
  static const double homeShortcutRowHeight = albumCardSizeMobileDefault + 60;

  /// Alto de una casilla de la rejilla `Browse` de búsqueda (2 columnas),
  /// fijado explícitamente por la especificación en 86 px.
  static const double browseTileHeight = 86;
}
