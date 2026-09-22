import 'package:flutter/material.dart';

import '../app/theme/app_colors.dart';
import '../app/theme/app_spacing.dart';
import '../app/theme/app_typography.dart';
import '../app/theme/melora_shell.dart';
import '../domain/track.dart';
import 'strings/app_strings.dart';

/// Etiqueta de estado de una pista, resuelta siempre desde el tema
/// (`AppColors.colorForAvailability`) y desde `AppStrings.availabilityLabel`,
/// nunca con literales de color o texto.
///
/// Dos presentaciones según [shell]: punto de color + texto en móvil, chip
/// con fondo de color en desktop (`m0-client-architecture.md` §4).
class StateChip extends StatelessWidget {
  const StateChip({required this.availability, required this.shell, super.key});

  final Availability availability;
  final MeloraShell shell;

  @override
  Widget build(BuildContext context) {
    final Color color = AppColors.colorForAvailability(availability);
    final String label = AppStrings.availabilityLabel(availability, shell);
    final TextStyle textStyle = AppTypography.statusLabel.copyWith(
      color: color,
    );

    if (shell == MeloraShell.mobile) {
      return Row(
        mainAxisSize: MainAxisSize.min,
        children: <Widget>[
          Container(
            width: AppSpacing.stateDotSize,
            height: AppSpacing.stateDotSize,
            decoration: BoxDecoration(color: color, shape: BoxShape.circle),
          ),
          const SizedBox(width: AppSpacing.sm),
          Text(label, style: textStyle),
        ],
      );
    }

    // Escritorio (D:L476-479): píldora teñida con punto y texto de 10,5 px.
    // "Not on server" va en gris neutro, como en el prototipo.
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
      decoration: BoxDecoration(
        color: availability == Availability.notAvailable
            ? const Color(0x0FFFFFFF)
            : AppColors.tint(color, 0.14),
        borderRadius: BorderRadius.circular(99),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: <Widget>[
          Container(
            width: 5,
            height: 5,
            decoration: BoxDecoration(color: color, shape: BoxShape.circle),
          ),
          const SizedBox(width: 6),
          Flexible(
            child: Text(
              label,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: textStyle.copyWith(
                fontSize: 10.5,
                fontWeight: FontWeight.w700,
              ),
            ),
          ),
        ],
      ),
    );
  }
}
