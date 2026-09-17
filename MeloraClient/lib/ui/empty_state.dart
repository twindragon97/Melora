import 'package:flutter/material.dart';

import '../app/theme/app_colors.dart';
import '../app/theme/app_spacing.dart';
import '../app/theme/app_typography.dart';
import '../app/theme/melora_shell.dart';
import 'primary_button.dart';

/// Estado transversal para listas y secciones vacías: icono en un tile,
/// título, texto explicativo y CTA opcional con degradado.
class EmptyState extends StatelessWidget {
  const EmptyState({
    required this.icon,
    required this.title,
    required this.shell,
    this.message,
    this.actionLabel,
    this.onActionTap,
    super.key,
  });

  final IconData icon;
  final String title;
  final String? message;
  final MeloraShell shell;

  final String? actionLabel;
  final VoidCallback? onActionTap;

  @override
  Widget build(BuildContext context) {
    final String? message = this.message;
    final String? actionLabel = this.actionLabel;

    return Center(
      child: Padding(
        padding: const EdgeInsets.all(AppSpacing.xl),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: <Widget>[
            _StateIconTile(icon: icon),
            const SizedBox(height: AppSpacing.lg),
            Text(
              title,
              style: AppTypography.sectionTitle,
              textAlign: TextAlign.center,
            ),
            if (message != null) ...<Widget>[
              const SizedBox(height: AppSpacing.sm),
              Text(
                message,
                style: AppTypography.caption,
                textAlign: TextAlign.center,
              ),
            ],
            if (actionLabel != null) ...<Widget>[
              const SizedBox(height: AppSpacing.lg),
              PrimaryButton(
                label: actionLabel,
                onPressed: onActionTap,
                shell: shell,
              ),
            ],
          ],
        ),
      ),
    );
  }
}

class _StateIconTile extends StatelessWidget {
  const _StateIconTile({required this.icon});

  final IconData icon;

  @override
  Widget build(BuildContext context) {
    return Container(
      width: AppSpacing.stateIconTileSize,
      height: AppSpacing.stateIconTileSize,
      alignment: Alignment.center,
      decoration: BoxDecoration(
        color: AppColors.surfaceRaised,
        borderRadius: BorderRadius.circular(AppSpacing.radiusCardMobileSmall),
      ),
      child: Icon(
        icon,
        color: AppColors.textMuted,
        size: AppSpacing.stateIconSize,
      ),
    );
  }
}
