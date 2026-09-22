import 'package:flutter/material.dart';

import '../app/theme/app_colors.dart';
import '../app/theme/app_typography.dart';
import 'strings/app_strings.dart';

/// Encabezado de sección (M:L140, L158-161): título de 16,5 px y, a la
/// derecha, un texto discreto opcional.
///
/// Cuando la sección es privada del usuario, ese texto es "Only yours". En el
/// prototipo es un texto gris alineado por la línea base, no un chip.
class SectionHeader extends StatelessWidget {
  const SectionHeader({
    required this.title,
    this.subtitle,
    this.trailingText,
    this.actionLabel,
    this.onActionTap,
    this.isPrivateToUser = false,
    this.small = false,
    super.key,
  });

  final String title;

  /// Línea explicativa bajo el título.
  final String? subtitle;

  /// Texto gris a la derecha, por ejemplo un recuento.
  final String? trailingText;

  final String? actionLabel;
  final VoidCallback? onActionTap;

  /// Marca la sección como privada del usuario con "Only yours" a la derecha.
  final bool isPrivateToUser;

  /// Variante de 15,5 px de Búsqueda ("Recent searches", "Browse").
  final bool small;

  @override
  Widget build(BuildContext context) {
    final String? trailing =
        trailingText ?? (isPrivateToUser ? AppStrings.sectionOnlyYours : null);

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      mainAxisSize: MainAxisSize.min,
      children: <Widget>[
        Row(
          crossAxisAlignment: CrossAxisAlignment.baseline,
          textBaseline: TextBaseline.alphabetic,
          children: <Widget>[
            Expanded(
              child: Text(
                title,
                style: small
                    ? AppTypography.sectionTitleSmall
                    : AppTypography.sectionTitle,
              ),
            ),
            if (trailing != null)
              Text(
                trailing,
                style: AppTypography.chip.copyWith(
                  fontSize: 12,
                  color: AppColors.textFaint,
                ),
              ),
            if (actionLabel != null)
              GestureDetector(
                onTap: onActionTap,
                child: Padding(
                  padding: const EdgeInsets.only(left: 12),
                  child: Text(actionLabel!, style: AppTypography.listValue),
                ),
              ),
          ],
        ),
        if (subtitle != null) ...<Widget>[
          const SizedBox(height: 4),
          Text(subtitle!, style: AppTypography.caption),
        ],
      ],
    );
  }
}
