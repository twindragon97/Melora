import 'package:flutter/material.dart';

import '../app/theme/app_colors.dart';
import '../app/theme/app_spacing.dart';
import '../app/theme/app_typography.dart';
import '../app/theme/melora_shell.dart';

/// Presentación visual de un toast de Melora.
///
/// Solo recibe el mensaje actual: no decide cuándo mostrarse ni durante
/// cuánto tiempo (eso vive en `toastControllerProvider`). Se coloca encima
/// del mini-player y la barra de navegación en móvil, y centrado abajo
/// sobre la barra de reproducción en desktop. Debe usarse dentro de un
/// `Stack` que cubra la pantalla.
class MeloraToast extends StatelessWidget {
  const MeloraToast({required this.message, required this.shell, super.key});

  final String message;
  final MeloraShell shell;

  @override
  Widget build(BuildContext context) {
    final double bottomOffset = shell == MeloraShell.mobile
        ? AppSpacing.miniPlayerHeight +
              AppSpacing.bottomNavHeight +
              AppSpacing.md
        : AppSpacing.playbackBarHeight + AppSpacing.md;

    return Positioned(
      left: 0,
      right: 0,
      bottom: bottomOffset,
      child: Align(
        child: Container(
          padding: const EdgeInsets.symmetric(
            horizontal: AppSpacing.lg,
            vertical: AppSpacing.sm,
          ),
          decoration: BoxDecoration(
            color: AppColors.surfaceRaised,
            borderRadius: BorderRadius.circular(AppSpacing.radiusPill),
          ),
          child: Text(
            message,
            style: AppTypography.body,
            textAlign: TextAlign.center,
          ),
        ),
      ),
    );
  }
}
