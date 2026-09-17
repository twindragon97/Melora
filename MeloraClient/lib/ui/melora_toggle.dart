import 'package:flutter/material.dart';

import '../app/theme/app_colors.dart';
import '../app/theme/app_spacing.dart';

/// Interruptor 44×26 del diseño de Melora, con estado deshabilitado.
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
      child: AnimatedContainer(
        duration: AppSpacing.toggleAnimationDuration,
        width: AppSpacing.toggleWidth,
        height: AppSpacing.toggleHeight,
        padding: const EdgeInsets.all(AppSpacing.togglePadding),
        decoration: BoxDecoration(
          color: _trackColor,
          borderRadius: BorderRadius.circular(AppSpacing.radiusPill),
        ),
        child: AnimatedAlign(
          duration: AppSpacing.toggleAnimationDuration,
          alignment: value ? Alignment.centerRight : Alignment.centerLeft,
          child: Container(
            width: AppSpacing.toggleThumbSize,
            height: AppSpacing.toggleThumbSize,
            decoration: BoxDecoration(
              color: _thumbColor,
              shape: BoxShape.circle,
            ),
          ),
        ),
      ),
    );
  }

  Color get _trackColor {
    if (_isDisabled) {
      return AppColors.surfaceSunken;
    }
    return value ? AppColors.blue : AppColors.surfaceRaised;
  }

  Color get _thumbColor {
    if (_isDisabled) {
      return AppColors.textDisabled;
    }
    return value ? AppColors.textPrimary : AppColors.textMuted;
  }
}
