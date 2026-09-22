import 'dart:math' as math;

import 'package:flutter/widgets.dart';

import 'app_colors.dart';
import 'melora_shell.dart';

/// Degradados de Melora, copiados del prototipo
/// (`Melora UI-UX Design/Melora App.dc.html`).
///
/// Todos los valores de este fichero salen del HTML de diseño: ángulos, colores
/// y paradas. El prototipo los escribe como `linear-gradient(<ángulo>deg, …)`
/// de CSS; [cssLinear] traduce esa notación a un [LinearGradient] de Flutter
/// para poder copiar los valores tal cual, sin reinterpretarlos.
abstract final class AppGradients {
  AppGradients._();

  /// Traduce un `linear-gradient(<angleDeg>deg, …)` de CSS.
  ///
  /// En CSS, 0° apunta hacia arriba y el ángulo crece en sentido horario. La
  /// dirección resultante en coordenadas de pantalla (y hacia abajo) es
  /// `(sin θ, -cos θ)`, y el degradado va del lado opuesto a ese.
  static LinearGradient cssLinear(
    double angleDeg,
    List<Color> colors, [
    List<double>? stops,
  ]) {
    final double radians = angleDeg * math.pi / 180;
    final double dx = math.sin(radians);
    final double dy = -math.cos(radians);
    return LinearGradient(
      begin: Alignment(-dx, -dy),
      end: Alignment(dx, dy),
      colors: colors,
      stops: stops,
    );
  }

  // -------------------------------------------------------------------------
  // Portadas por artista (`const G` del prototipo, M:L880-889).
  //
  // El prototipo no tiene imágenes: cada portada es uno de estos degradados
  // con dos iniciales encima. Por decisión del owner (2026-09-21), M0 las
  // reproduce tal cual; las carátulas reales llegan con el servidor (`D-41`).
  // -------------------------------------------------------------------------

  static final LinearGradient coverThunder = cssLinear(140, const <Color>[
    Color(0xFF2E7BFF),
    Color(0xFF8B3DFF),
  ]);
  static final LinearGradient coverBlack = cssLinear(140, const <Color>[
    Color(0xFF151828),
    Color(0xFF5B2E9E),
  ]);
  static final LinearGradient coverPuppets = cssLinear(140, const <Color>[
    Color(0xFF8B3DFF),
    Color(0xFFFF2D87),
  ]);
  static final LinearGradient coverGnr = cssLinear(140, const <Color>[
    Color(0xFFFF2D87),
    Color(0xFFF2A8F0),
  ]);
  static final LinearGradient coverZep = cssLinear(140, const <Color>[
    Color(0xFF0EA5E9),
    Color(0xFF2E7BFF),
  ]);
  static final LinearGradient coverQueen = cssLinear(140, const <Color>[
    Color(0xFF6E3BFF),
    Color(0xFF2E7BFF),
  ]);
  static final LinearGradient coverMix = cssLinear(
    150,
    const <Color>[Color(0xFF2E7BFF), Color(0xFF8B3DFF), Color(0xFFFF2D87)],
    const <double>[0, 0.55, 1],
  );
  static final LinearGradient coverNight = cssLinear(150, const <Color>[
    Color(0xFF101427),
    Color(0xFF3A1C6B),
  ]);

  /// Paleta de portadas por clave. La clave la fija el mock por artista o por
  /// álbum; si llega una clave desconocida se usa [coverMix].
  static LinearGradient cover(String key) => switch (key) {
    'thunder' => coverThunder,
    'black' => coverBlack,
    'puppets' => coverPuppets,
    'gnr' => coverGnr,
    'zep' => coverZep,
    'queen' => coverQueen,
    'night' => coverNight,
    _ => coverMix,
  };

  /// Color dominante de cada portada. El prototipo lo usa para teñir el hero
  /// de detalle (`detail.hero`, M:L1165) y el fondo del reproductor y la cola
  /// (`np.tint`, M:L891-900).
  static Color coverTint(String? key) => switch (key) {
    'thunder' => AppColors.blue,
    'black' => const Color(0xFF5B2E9E),
    'puppets' => AppColors.violet,
    'gnr' => AppColors.pink,
    'zep' => const Color(0xFF0EA5E9),
    'queen' => const Color(0xFF6E3BFF),
    'night' => const Color(0xFF3A1C6B),
    _ => AppColors.violet,
  };

  /// Brillo que el prototipo pone encima de cada portada.
  static final LinearGradient coverGloss = cssLinear(
    155,
    const <Color>[Color(0x2EFFFFFF), Color(0x00FFFFFF)],
    const <double>[0, 0.6],
  );

  /// Brillo de la fila de pista (`TrackRow.dc.html`, un poco más suave).
  static final LinearGradient rowCoverGloss = cssLinear(
    160,
    const <Color>[Color(0x29FFFFFF), Color(0x00FFFFFF)],
    const <double>[0, 0.55],
  );

  /// Oscurecido inferior de las tarjetas de playlist de Home.
  static const LinearGradient playlistCardShade = LinearGradient(
    begin: Alignment.topCenter,
    end: Alignment.bottomCenter,
    colors: <Color>[Color(0x0006070E), Color(0x8C06070E)],
    stops: <double>[0.4, 1],
  );

  /// Velo de las tarjetas de mix (claro arriba, oscuro abajo).
  static const LinearGradient mixCardShade = LinearGradient(
    begin: Alignment.topCenter,
    end: Alignment.bottomCenter,
    colors: <Color>[Color(0x24FFFFFF), Color(0x00FFFFFF), Color(0x9906070E)],
    stops: <double>[0, 0.45, 1],
  );

  // -------------------------------------------------------------------------
  // Botones y acentos.
  // -------------------------------------------------------------------------

  /// Botón primario de conexión e inicio de sesión (M:L80, L121).
  static final LinearGradient cta = cssLinear(
    100,
    const <Color>[AppColors.blue, AppColors.violet, AppColors.pink],
    const <double>[0, 0.55, 1],
  );

  /// Variante cian: Play del detalle, "Find music", "Discover music" y
  /// "Connect Last.fm" (M:L302, L340, L444, L1502).
  static final LinearGradient ctaCyan = cssLinear(
    100,
    const <Color>[AppColors.cyan, AppColors.violet, AppColors.pink],
    const <double>[0, 0.55, 1],
  );

  /// Contador del sidebar de escritorio y punto del toast (D:L76, D:L828).
  static final LinearGradient navCount = cssLinear(120, const <Color>[
    AppColors.cyan,
    AppColors.pink,
  ]);

  /// Play de la barra de reproducción de escritorio (D:L776).
  static final LinearGradient ctaCyanDiagonal = cssLinear(
    135,
    const <Color>[AppColors.cyan, AppColors.violet, AppColors.pink],
    const <double>[0, 0.55, 1],
  );

  /// Barra de progreso de escritorio, que empieza en cian (D:L783).
  static final LinearGradient progressCyan = cssLinear(
    90,
    const <Color>[AppColors.cyan, AppColors.violet, AppColors.pink],
    const <double>[0, 0.6, 1],
  );

  /// Píldora "Download" de una fila de escritorio (D:L1042).
  static final LinearGradient actionCyan = cssLinear(100, const <Color>[
    AppColors.cyan,
    AppColors.violet,
  ]);

  /// Icono de "Playing from" en la cola (M:L815).
  static final LinearGradient queueSource = cssLinear(
    150,
    const <Color>[AppColors.cyan, AppColors.violet, AppColors.pink],
    const <double>[0, 0.55, 1],
  );

  /// Pastilla "Download" de una fila y relleno del interruptor activo.
  static final LinearGradient action = cssLinear(100, const <Color>[
    AppColors.blue,
    AppColors.violet,
  ]);

  /// Barras de progreso: reproducción, mini-player y descarga.
  static final LinearGradient progress = cssLinear(
    90,
    const <Color>[AppColors.blue, AppColors.violet, AppColors.pink],
    const <double>[0, 0.6, 1],
  );

  /// Botón de play del mini-player y casilla "Remember this device".
  static final LinearGradient playSmall = cssLinear(135, const <Color>[
    AppColors.blue,
    AppColors.violet,
  ]);

  /// Botón de play grande del reproductor.
  static final LinearGradient playLarge = cssLinear(
    135,
    const <Color>[AppColors.blue, AppColors.violet, AppColors.pink],
    const <double>[0, 0.55, 1],
  );

  /// Forma activa de la barra de navegación.
  static final LinearGradient navActive = cssLinear(135, const <Color>[
    AppColors.blue,
    AppColors.pink,
  ]);

  /// Insignia contadora de la navegación y punto del toast.
  static final LinearGradient badge = cssLinear(120, const <Color>[
    AppColors.blue,
    AppColors.pink,
  ]);

  /// Insignia "New" de "Because you played…".
  static final LinearGradient newBadge = cssLinear(100, const <Color>[
    AppColors.blue,
    AppColors.pink,
  ]);

  /// Punto de "liked" en una fila.
  static final LinearGradient likedDot = cssLinear(135, const <Color>[
    AppColors.pink,
    Color(0xFFF2A8F0),
  ]);

  /// Avatar de Home (M:L136).
  static final LinearGradient avatarHome = cssLinear(
    140,
    const <Color>[AppColors.blue, AppColors.violet, AppColors.pink],
    const <double>[0, 0.55, 1],
  );

  /// Avatar de Profile (M:L463).
  static final LinearGradient avatarProfile = cssLinear(
    140,
    const <Color>[AppColors.cyan, AppColors.violet, AppColors.pink],
    const <double>[0, 0.55, 1],
  );

  /// Degradado primario según el shell. El móvil empieza en azul y el desktop
  /// en cian; la divergencia está observada en los dos prototipos.
  static LinearGradient primary(MeloraShell shell) => switch (shell) {
    MeloraShell.mobile => cta,
    MeloraShell.desktop => ctaCyan,
  };

  /// Tarjeta de Last.fm y aviso de personalización (M:L661).
  static final LinearGradient lastFmCard = cssLinear(150, const <Color>[
    Color(0x24FF2D87),
    Color(0x1A2E7BFF),
  ]);

  /// Tarjeta de administración del perfil (M:L486).
  static final LinearGradient adminCard = cssLinear(150, const <Color>[
    Color(0x1AFFB238),
    Color(0x148B3DFF),
  ]);

  /// Icono del estado vacío de Descargas (M:L297).
  static final LinearGradient emptyDownloads = cssLinear(150, const <Color>[
    Color(0x382E7BFF),
    Color(0x2EFF2D87),
  ]);

  /// Icono del estado vacío de listas (M:L441).
  static final LinearGradient emptyList = cssLinear(150, const <Color>[
    Color(0x3DFF2D87),
    Color(0x298B3DFF),
  ]);

  /// Portadas de respaldo para contenido sin clave de degradado.
  static final List<LinearGradient> artworkFallbacks = <LinearGradient>[
    coverThunder,
    coverPuppets,
    coverGnr,
    coverZep,
    coverQueen,
    coverMix,
    coverNight,
    coverBlack,
  ];
}
