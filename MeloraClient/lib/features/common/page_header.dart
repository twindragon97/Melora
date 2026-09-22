/// Cabeceras de página del prototipo móvil.
library;

import 'package:flutter/material.dart';

import '../../app/theme/app_colors.dart';
import '../../app/theme/app_typography.dart';
import '../detail/detail_scaffold.dart';

/// Botón atrás redondo y título de 23 px (M:L431-434, L622-625).
class PageHeader extends StatelessWidget {
  const PageHeader({
    required this.title,
    this.trailing,
    this.small = false,
    this.onBack,
    super.key,
  });

  final String title;
  final Widget? trailing;

  /// Título de 21 px, el de las subvistas de perfil y administración.
  final bool small;

  final VoidCallback? onBack;

  @override
  Widget build(BuildContext context) {
    return Row(
      children: <Widget>[
        RoundBackButton(onPressed: onBack),
        const SizedBox(width: 12),
        Expanded(
          child: Text(
            title,
            style: small ? AppTypography.subTitle : AppTypography.pageTitle,
          ),
        ),
        ?trailing,
      ],
    );
  }
}

/// Insignia en píldora con un punto: "Only you can see this" (M:L435-438).
class DotBadge extends StatelessWidget {
  const DotBadge({
    required this.label,
    required this.color,
    this.background,
    super.key,
  });

  final String label;
  final Color color;

  /// Fondo; por defecto, el color con un 12 % de opacidad.
  final Color? background;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 13, vertical: 8),
      decoration: BoxDecoration(
        color: background ?? AppColors.tint(color, 0.12),
        borderRadius: BorderRadius.circular(99),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: <Widget>[
          Container(
            width: 7,
            height: 7,
            decoration: BoxDecoration(color: color, shape: BoxShape.circle),
          ),
          const SizedBox(width: 9),
          Text(
            label,
            style: AppTypography.chip.copyWith(fontSize: 12, color: color),
          ),
        ],
      ),
    );
  }
}
