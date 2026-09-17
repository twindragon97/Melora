import 'package:flutter/material.dart';

import '../app/theme/app_colors.dart';
import '../app/theme/app_spacing.dart';
import '../app/theme/app_typography.dart';
import '../app/theme/melora_shell.dart';
import 'primary_button.dart';
import 'strings/app_strings.dart';

/// Estado transversal para secciones a las que el usuario no tiene acceso.
///
/// El texto explica que faltan permisos, **sin revelar qué contiene** la
/// sección restringida (`m0-client-architecture.md` §9.1).
class RestrictedState extends StatelessWidget {
  const RestrictedState({
    required this.shell,
    this.icon = Icons.lock_outline,
    this.title = AppStrings.restrictedStateTitle,
    this.message = AppStrings.restrictedStateMessage,
    this.actionLabel,
    this.onActionTap,
    super.key,
  });

  final IconData icon;
  final String title;
  final String message;
  final MeloraShell shell;

  final String? actionLabel;
  final VoidCallback? onActionTap;

  @override
  Widget build(BuildContext context) {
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
            const SizedBox(height: AppSpacing.sm),
            Text(
              message,
              style: AppTypography.caption,
              textAlign: TextAlign.center,
            ),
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
