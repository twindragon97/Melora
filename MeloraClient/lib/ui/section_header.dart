import 'package:flutter/material.dart';

import '../app/theme/app_colors.dart';
import '../app/theme/app_spacing.dart';
import '../app/theme/app_typography.dart';
import 'strings/app_strings.dart';

/// Encabezado de sección: título, subtítulo opcional, acción opcional a la
/// derecha y la etiqueta `Only yours` para marcar contenido privado del
/// usuario actual (likes, playlists propias, historial...).
class SectionHeader extends StatelessWidget {
  const SectionHeader({
    required this.title,
    this.subtitle,
    this.actionLabel,
    this.onActionTap,
    this.isPrivateToUser = false,
    super.key,
  });

  final String title;
  final String? subtitle;

  /// Etiqueta de la acción opcional a la derecha (por ejemplo, "See all").
  final String? actionLabel;
  final VoidCallback? onActionTap;

  /// Marca esta sección como privada del usuario actual con la etiqueta
  /// `Only yours`.
  final bool isPrivateToUser;

  @override
  Widget build(BuildContext context) {
    return Row(
      crossAxisAlignment: CrossAxisAlignment.center,
      children: <Widget>[
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            mainAxisSize: MainAxisSize.min,
            children: <Widget>[
              Row(
                mainAxisSize: MainAxisSize.min,
                children: <Widget>[
                  Text(title, style: AppTypography.sectionTitle),
                  if (isPrivateToUser) ...<Widget>[
                    const SizedBox(width: AppSpacing.sm),
                    const _OnlyYoursBadge(),
                  ],
                ],
              ),
              if (subtitle != null) ...<Widget>[
                const SizedBox(height: AppSpacing.xs),
                Text(subtitle!, style: AppTypography.rowSubtitle),
              ],
            ],
          ),
        ),
        if (actionLabel != null)
          TextButton(onPressed: onActionTap, child: Text(actionLabel!)),
      ],
    );
  }
}

class _OnlyYoursBadge extends StatelessWidget {
  const _OnlyYoursBadge();

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(
        horizontal: AppSpacing.sm,
        vertical: AppSpacing.xs,
      ),
      decoration: BoxDecoration(
        color: AppColors.surfaceRaised,
        borderRadius: BorderRadius.circular(AppSpacing.radiusPill),
      ),
      child: const Text(
        AppStrings.sectionOnlyYours,
        style: AppTypography.caption,
      ),
    );
  }
}
