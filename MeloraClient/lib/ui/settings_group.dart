import 'package:flutter/material.dart';

import '../app/theme/app_colors.dart';
import '../app/theme/app_spacing.dart';
import '../app/theme/app_typography.dart';
import '../app/theme/melora_shell.dart';
import 'melora_toggle.dart';

enum _SettingsRowKind { label, value, toggle, navigable }

/// Descripción de una fila de [SettingsGroup].
///
/// No es un widget: es el contrato de datos que consume `SettingsGroup`
/// para dibujar cada fila (etiqueta + subtítulo, valor a la derecha,
/// interruptor o acción navegable), incluido el caso de fila deshabilitada
/// con motivo.
class SettingsRow {
  const SettingsRow.label({required this.label, this.subtitle})
    : _kind = _SettingsRowKind.label,
      value = null,
      onTap = null,
      toggleValue = null,
      onToggleChanged = null,
      disabledReason = null;

  const SettingsRow.value({
    required this.label,
    required this.value,
    this.subtitle,
    this.onTap,
  }) : _kind = _SettingsRowKind.value,
       toggleValue = null,
       onToggleChanged = null,
       disabledReason = null;

  const SettingsRow.toggle({
    required this.label,
    required this.toggleValue,
    required this.onToggleChanged,
    this.subtitle,
    this.disabledReason,
  }) : _kind = _SettingsRowKind.toggle,
       value = null,
       onTap = null;

  const SettingsRow.navigable({
    required this.label,
    required this.onTap,
    this.subtitle,
    this.disabledReason,
  }) : _kind = _SettingsRowKind.navigable,
       value = null,
       toggleValue = null,
       onToggleChanged = null;

  final _SettingsRowKind _kind;
  final String label;
  final String? subtitle;
  final String? value;
  final VoidCallback? onTap;
  final bool? toggleValue;
  final ValueChanged<bool>? onToggleChanged;

  /// Motivo mostrado cuando la fila está deshabilitada (interruptor sin
  /// `onToggleChanged` o acción navegable sin `onTap`).
  final String? disabledReason;

  bool get _isDisabled {
    switch (_kind) {
      case _SettingsRowKind.toggle:
        return onToggleChanged == null;
      case _SettingsRowKind.navigable:
        return onTap == null;
      case _SettingsRowKind.label:
      case _SettingsRowKind.value:
        return false;
    }
  }
}

/// Tarjeta de un grupo de ajustes con sus filas.
class SettingsGroup extends StatelessWidget {
  const SettingsGroup({
    required this.rows,
    required this.shell,
    this.title,
    super.key,
  });

  final String? title;
  final List<SettingsRow> rows;
  final MeloraShell shell;

  @override
  Widget build(BuildContext context) {
    final double radius = shell == MeloraShell.mobile
        ? AppSpacing.radiusCardMobileSmall
        : AppSpacing.radiusCardDesktopSmall;

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      mainAxisSize: MainAxisSize.min,
      children: <Widget>[
        if (title != null) ...<Widget>[
          Text(title!, style: AppTypography.sectionTitle),
          const SizedBox(height: AppSpacing.sm),
        ],
        DecoratedBox(
          decoration: BoxDecoration(
            color: AppColors.surfaceRaised,
            borderRadius: BorderRadius.circular(radius),
          ),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: <Widget>[
              for (int i = 0; i < rows.length; i++) ...<Widget>[
                if (i != 0)
                  const Divider(
                    height: AppSpacing.dividerThickness,
                    indent: AppSpacing.lg,
                    endIndent: AppSpacing.lg,
                  ),
                _SettingsRowTile(row: rows[i]),
              ],
            ],
          ),
        ),
      ],
    );
  }
}

class _SettingsRowTile extends StatelessWidget {
  const _SettingsRowTile({required this.row});

  final SettingsRow row;

  @override
  Widget build(BuildContext context) {
    final Color labelColor = row._isDisabled
        ? AppColors.textDisabled
        : AppColors.textPrimary;
    final String? supportText = row.disabledReason ?? row.subtitle;

    final Widget content = Padding(
      padding: const EdgeInsets.symmetric(
        horizontal: AppSpacing.lg,
        vertical: AppSpacing.md,
      ),
      child: Row(
        children: <Widget>[
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              mainAxisSize: MainAxisSize.min,
              children: <Widget>[
                Text(
                  row.label,
                  style: AppTypography.body.copyWith(color: labelColor),
                ),
                if (supportText != null) ...<Widget>[
                  const SizedBox(height: AppSpacing.xs),
                  Text(supportText, style: AppTypography.caption),
                ],
              ],
            ),
          ),
          _trailing(),
        ],
      ),
    );

    if (row.onTap == null) {
      return content;
    }
    return InkWell(onTap: row.onTap, child: content);
  }

  Widget _trailing() {
    switch (row._kind) {
      case _SettingsRowKind.value:
        return Text(row.value ?? '', style: AppTypography.rowSubtitle);
      case _SettingsRowKind.toggle:
        return MeloraToggle(
          value: row.toggleValue ?? false,
          onChanged: row.onToggleChanged,
        );
      case _SettingsRowKind.navigable:
        return const Icon(Icons.chevron_right, color: AppColors.textFaint);
      case _SettingsRowKind.label:
        return const SizedBox.shrink();
    }
  }
}
