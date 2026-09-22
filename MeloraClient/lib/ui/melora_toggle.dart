import 'package:flutter/material.dart';

import '../app/theme/app_colors.dart';
import '../app/theme/app_gradients.dart';
import '../app/theme/app_spacing.dart';

/// Interruptor 44×26 del prototipo (M:L1206): pista con el degradado azul-violeta
/// cuando está activo, gris translúcido cuando no, y el punto siempre blanco.
/// Deshabilitado, se atenúa entero.
class MeloraToggle extends StatelessWidget {
  const MeloraToggle({required this.value, required this.onChanged, super.key});

  final bool value;

  /// `null` deshabilita el interruptor.
  final ValueChanged<bool>? onChanged;

  bool get _isDisabled => onChanged == null;

  @override
  Widget build(BuildContext context) {
    final ValueChanged<bool>? onChanged = this.onChanged;

    return GestureDetector(
      onTap: _isDisabled ? null : () => onChanged!(!value),
      child: Opacity(
        opacity: _isDisabled ? 0.4 : 1,
        child: AnimatedContainer(
          duration: AppSpacing.toggleAnimationDuration,
          width: AppSpacing.toggleWidth,
          height: AppSpacing.toggleHeight,
          padding: const EdgeInsets.all(AppSpacing.togglePadding),
          decoration: BoxDecoration(
            color: value ? null : AppColors.toggleOff,
            gradient: value ? AppGradients.action : null,
            borderRadius: BorderRadius.circular(AppSpacing.radiusPill),
          ),
          child: AnimatedAlign(
            duration: AppSpacing.toggleAnimationDuration,
            alignment: value ? Alignment.centerRight : Alignment.centerLeft,
            child: Container(
              width: AppSpacing.toggleThumbSize,
              height: AppSpacing.toggleThumbSize,
              decoration: const BoxDecoration(
                color: Colors.white,
                shape: BoxShape.circle,
              ),
            ),
          ),
        ),
      ),
    );
  }
}
