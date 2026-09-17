import 'package:flutter/material.dart';

import '../app/theme/app_colors.dart';
import '../app/theme/app_gradients.dart';
import '../app/theme/app_spacing.dart';
import '../app/theme/app_typography.dart';
import '../app/theme/melora_shell.dart';

/// Fila de chips de filtro o pestaña con selección única.
///
/// Se usa tanto para los filtros All/Songs/Artists/Albums de búsqueda como
/// para las pestañas de `Your Library` en desktop. Las etiquetas las decide
/// quien la usa: este widget no conoce ningún texto de dominio.
class FilterChips extends StatelessWidget {
  const FilterChips({
    required this.labels,
    required this.selectedIndex,
    required this.onSelected,
    required this.shell,
    super.key,
  });

  final List<String> labels;
  final int selectedIndex;
  final ValueChanged<int> onSelected;
  final MeloraShell shell;

  @override
  Widget build(BuildContext context) {
    return SingleChildScrollView(
      scrollDirection: Axis.horizontal,
      child: Row(
        children: <Widget>[
          for (int i = 0; i < labels.length; i++) ...<Widget>[
            if (i != 0) const SizedBox(width: AppSpacing.sm),
            _FilterChip(
              label: labels[i],
              isSelected: i == selectedIndex,
              shell: shell,
              onTap: () => onSelected(i),
            ),
          ],
        ],
      ),
    );
  }
}

class _FilterChip extends StatelessWidget {
  const _FilterChip({
    required this.label,
    required this.isSelected,
    required this.shell,
    required this.onTap,
  });

  final String label;
  final bool isSelected;
  final MeloraShell shell;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final Color foreground = isSelected
        ? AppColors.textPrimary
        : AppColors.textSecondary;

    return GestureDetector(
      onTap: onTap,
      child: Container(
        padding: const EdgeInsets.symmetric(
          horizontal: AppSpacing.lg,
          vertical: AppSpacing.sm,
        ),
        decoration: BoxDecoration(
          gradient: isSelected ? AppGradients.primary(shell) : null,
          color: isSelected ? null : AppColors.surfaceRaised,
          borderRadius: BorderRadius.circular(AppSpacing.radiusPill),
        ),
        child: Text(
          label,
          style: AppTypography.button.copyWith(color: foreground),
        ),
      ),
    );
  }
}
