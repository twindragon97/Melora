import 'package:flutter/material.dart';

import '../app/theme/app_colors.dart';
import '../app/theme/app_spacing.dart';
import '../app/theme/app_typography.dart';
import '../app/theme/melora_shell.dart';
import 'primary_button.dart';
import 'strings/app_strings.dart';

/// Estado transversal de error, con acción de reintentar.
class ErrorState extends StatelessWidget {
  const ErrorState({
    required this.icon,
    required this.title,
    required this.shell,
    this.message,
    this.onRetry,
    this.retryLabel = AppStrings.retry,
    super.key,
  });

  final IconData icon;
  final String title;
  final String? message;
  final MeloraShell shell;

  /// `null` no ofrece la acción de reintentar (el CTA es opcional).
  final VoidCallback? onRetry;
  final String retryLabel;

  @override
  Widget build(BuildContext context) {
    final String? message = this.message;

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
            if (onRetry != null) ...<Widget>[
              const SizedBox(height: AppSpacing.lg),
              PrimaryButton(
                label: retryLabel,
                onPressed: onRetry,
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
