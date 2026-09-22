import 'package:flutter/material.dart';

import '../app/theme/app_colors.dart';
import '../app/theme/app_typography.dart';
import '../app/theme/melora_shell.dart';

/// Fila de chips de selección única (M:L231-235 y `chip`, M:L1151): píldoras de
/// 36 px; la activa se tiñe de azul con borde azul, las demás casi
/// transparentes. Se desplaza en horizontal si no caben.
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
      padding: const EdgeInsets.only(bottom: 2),
      child: Row(
        children: <Widget>[
          for (int i = 0; i < labels.length; i++) ...<Widget>[
            if (i > 0) const SizedBox(width: 8),
            _Chip(
              label: labels[i],
              selected: i == selectedIndex,
              height: shell == MeloraShell.desktop ? 34 : 36,
              onTap: () => onSelected(i),
            ),
          ],
        ],
      ),
    );
  }
}

class _Chip extends StatelessWidget {
  const _Chip({
    required this.label,
    required this.selected,
    required this.height,
    required this.onTap,
  });

  final String label;
  final bool selected;

  /// 36 px en móvil (M:L232) y 34 en escritorio (D:L230).
  final double height;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return Semantics(
      button: true,
      selected: selected,
      child: GestureDetector(
        onTap: onTap,
        child: Container(
          constraints: BoxConstraints(minHeight: height),
          padding: const EdgeInsets.symmetric(horizontal: 15),
          alignment: Alignment.center,
          decoration: BoxDecoration(
            color: selected
                ? AppColors.tint(AppColors.blue, 0.16)
                : const Color(0x08FFFFFF),
            borderRadius: BorderRadius.circular(99),
            border: Border.all(
              color: selected
                  ? AppColors.tint(AppColors.blue, 0.5)
                  : AppColors.cardBorder,
            ),
          ),
          child: Text(
            label,
            style: AppTypography.chip.copyWith(
              color: selected ? AppColors.blueLight : AppColors.textSecondary,
            ),
          ),
        ),
      ),
    );
  }
}
