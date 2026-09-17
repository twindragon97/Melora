import 'package:flutter/widgets.dart';

import 'app_colors.dart';
import 'melora_shell.dart';

/// Degradados únicos de Melora (`m0-client-architecture.md` §4).
///
/// La divergencia del degradado primario entre móvil y desktop está
/// observada y es intencionada: no se unifica sin decisión del owner.
abstract final class AppGradients {
  AppGradients._();

  static const LinearGradient primaryMobile = LinearGradient(
    begin: Alignment.topLeft,
    end: Alignment.bottomRight,
    colors: [AppColors.blue, AppColors.violet, AppColors.pink],
  );

  static const LinearGradient primaryDesktop = LinearGradient(
    begin: Alignment.topLeft,
    end: Alignment.bottomRight,
    colors: [AppColors.cyan, AppColors.violet, AppColors.pink],
  );

  /// Degradado primario según el shell activo.
  static LinearGradient primary(MeloraShell shell) {
    switch (shell) {
      case MeloraShell.mobile:
        return primaryMobile;
      case MeloraShell.desktop:
        return primaryDesktop;
    }
  }

  /// Degradado del botón de llamada a la acción en un estado vacío.
  ///
  /// Decisión de este bloque: la especificación pide este degradado pero no
  /// fija sus colores, así que se reutiliza el degradado primario del shell.
  /// A revisar cuando el owner apruebe un estilo propio para estados vacíos.
  static LinearGradient emptyStateCta(MeloraShell shell) => primary(shell);

  /// Degradados de respaldo para carátulas sin artwork (`D-41`, bloque
  /// B4a). `ArtworkImage` elige uno con
  /// `ArtworkFallback.gradientIndex % artworkFallbacks.length`, así que el
  /// mismo id de origen siempre cae en el mismo degradado. Construidos
  /// rotando la paleta de acentos y semántica ya declarada en
  /// [AppColors]: ningún color nuevo, solo combinaciones nuevas.
  static const List<LinearGradient> artworkFallbacks = <LinearGradient>[
    LinearGradient(
      begin: Alignment.topLeft,
      end: Alignment.bottomRight,
      colors: [AppColors.blue, AppColors.violet],
    ),
    LinearGradient(
      begin: Alignment.topLeft,
      end: Alignment.bottomRight,
      colors: [AppColors.violet, AppColors.pink],
    ),
    LinearGradient(
      begin: Alignment.topLeft,
      end: Alignment.bottomRight,
      colors: [AppColors.pink, AppColors.cyan],
    ),
    LinearGradient(
      begin: Alignment.topLeft,
      end: Alignment.bottomRight,
      colors: [AppColors.cyan, AppColors.blue],
    ),
    LinearGradient(
      begin: Alignment.topLeft,
      end: Alignment.bottomRight,
      colors: [AppColors.success, AppColors.violet],
    ),
    LinearGradient(
      begin: Alignment.topLeft,
      end: Alignment.bottomRight,
      colors: [AppColors.warning, AppColors.pink],
    ),
    LinearGradient(
      begin: Alignment.topLeft,
      end: Alignment.bottomRight,
      colors: [AppColors.error, AppColors.violet],
    ),
  ];
}
