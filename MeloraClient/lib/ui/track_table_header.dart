import 'package:flutter/material.dart';

import '../app/theme/app_colors.dart';
import '../app/theme/app_spacing.dart';
import '../app/theme/app_typography.dart';
import 'strings/app_strings.dart';

/// Cabecera de columnas de `TrackTableRow` (desktop).
///
/// Sus anchos de columna deben coincidir con los de `TrackTableRow` para
/// que las filas queden alineadas debajo. [showCancelColumn] reserva el
/// hueco de la columna ✕ solo cuando la lista de abajo la usa (pantalla de
/// descargas).
class TrackTableHeader extends StatelessWidget {
  const TrackTableHeader({this.showCancelColumn = false, super.key});

  final bool showCancelColumn;

  @override
  Widget build(BuildContext context) {
    return Column(
      mainAxisSize: MainAxisSize.min,
      children: <Widget>[
        Padding(
          padding: const EdgeInsets.symmetric(
            horizontal: AppSpacing.md,
            vertical: AppSpacing.sm,
          ),
          child: Row(
            children: <Widget>[
              SizedBox(
                width: AppSpacing.trackTableIndexColumnWidth,
                child: _label(AppStrings.trackTableColumnIndex),
              ),
              const SizedBox(width: AppSpacing.md),
              Expanded(
                flex: 3,
                child: _label(AppStrings.trackTableColumnTitle),
              ),
              const SizedBox(width: AppSpacing.md),
              Expanded(child: _label(AppStrings.trackTableColumnAlbum)),
              const SizedBox(width: AppSpacing.md),
              Expanded(child: _label(AppStrings.trackTableColumnState)),
              const SizedBox(width: AppSpacing.md),
              SizedBox(
                width: AppSpacing.trackTableDurationColumnWidth,
                child: _label(AppStrings.trackTableColumnDuration),
              ),
              const SizedBox(width: AppSpacing.trackTableActionColumnWidth),
              const SizedBox(width: AppSpacing.trackTableIconColumnWidth),
              if (showCancelColumn)
                const SizedBox(width: AppSpacing.trackTableIconColumnWidth),
            ],
          ),
        ),
        const Divider(
          height: AppSpacing.dividerThickness,
          thickness: AppSpacing.dividerThickness,
          color: AppColors.textDisabled,
        ),
      ],
    );
  }

  Widget _label(String text) => Text(text, style: AppTypography.caption);
}
