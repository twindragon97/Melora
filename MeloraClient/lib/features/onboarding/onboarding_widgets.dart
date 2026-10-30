/// Piezas comunes de las pantallas de acceso, copiadas del prototipo
/// (M:L58-127): fondo con halo y banner de estado con punto de color. Los
/// campos de texto están en `ui/field_box.dart`.
library;

import 'package:flutter/material.dart';

import '../../app/theme/app_colors.dart';
import '../../app/theme/app_typography.dart';

/// Ruta del logo de Melora, copiado de `Melora UI-UX Design/assets/`.
const String meloraLogoAsset = 'assets/images/melora-logo.png';

/// Fondo de una pantalla de acceso: color de la app con un halo radial arriba
/// del color que se pase (`radial-gradient(460px 320px at 50% 0%, …)`).
class OnboardingBackground extends StatelessWidget {
  const OnboardingBackground({
    required this.glow,
    required this.child,
    super.key,
  });

  final Color glow;
  final Widget child;

  @override
  Widget build(BuildContext context) {
    return DecoratedBox(
      decoration: BoxDecoration(
        color: AppColors.app,
        gradient: RadialGradient(
          center: Alignment.topCenter,
          radius: 1.1,
          colors: <Color>[glow, glow.withValues(alpha: 0)],
          stops: const <double>[0, 0.7],
        ),
      ),
      child: child,
    );
  }
}

/// Banner de estado de la conexión (M:L71-77): punto de color, título y
/// explicación, sobre un fondo teñido del mismo color.
class StatusBanner extends StatelessWidget {
  const StatusBanner({
    required this.color,
    required this.title,
    this.message,
    this.icon,
    this.announce = false,
    super.key,
  });

  final Color color;
  final String title;
  final String? message;

  /// Sustituye al punto de color: para avisos que no deben depender sólo del
  /// color (ui-feedback R10).
  final IconData? icon;

  /// Lo anuncia el lector de pantalla al aparecer (región viva). Por defecto
  /// no, para no cambiar los banners de estado de la conexión.
  final bool announce;

  @override
  Widget build(BuildContext context) {
    final Widget banner = Container(
      width: double.infinity,
      padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 12),
      decoration: BoxDecoration(
        color: color.withValues(alpha: 0.12),
        borderRadius: BorderRadius.circular(14),
      ),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          if (icon != null)
            Padding(
              padding: const EdgeInsets.only(top: 1),
              child: Icon(icon, size: 16, color: color),
            )
          else
            Container(
              width: 7,
              height: 7,
              margin: const EdgeInsets.only(top: 6),
              decoration: BoxDecoration(color: color, shape: BoxShape.circle),
            ),
          const SizedBox(width: 9),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                Text(
                  title,
                  style: AppTypography.listTitle.copyWith(
                    fontSize: 13,
                    fontWeight: FontWeight.w700,
                    color: color,
                  ),
                ),
                if (message != null) ...<Widget>[
                  const SizedBox(height: 3),
                  Text(
                    message!,
                    style: AppTypography.caption.copyWith(height: 1.45),
                  ),
                ],
              ],
            ),
          ),
        ],
      ),
    );
    if (!announce) {
      return banner;
    }
    return Semantics(container: true, liveRegion: true, child: banner);
  }
}
