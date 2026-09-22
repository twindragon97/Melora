import 'package:flutter/material.dart';

import '../app/theme/app_colors.dart';
import '../app/theme/app_gradients.dart';
import '../app/theme/app_typography.dart';

/// Tarjeta de mix de "Made for you" (M:L164-169): 212×238, radio 22, entera
/// de un degradado, con la insignia arriba a la izquierda y el título y la
/// descripción abajo.
///
/// `D-50`: donde se enseñan mixes hace falta la atribución de Last.fm. La
/// tarjeta la pinta si llega [attribution]; mientras el texto oficial no esté
/// verificado no llega nada y no se dibuja nada.
class MixCard extends StatelessWidget {
  const MixCard({
    required this.badge,
    required this.title,
    required this.subtitle,
    required this.gradientKey,
    this.attribution,
    this.width = 212,
    this.height = 238,
    this.onTap,
    super.key,
  });

  final String badge;
  final String title;
  final String subtitle;
  final String gradientKey;
  final String? attribution;
  final double width;
  final double height;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    return GestureDetector(
      onTap: onTap,
      child: Container(
        width: width,
        height: height,
        clipBehavior: Clip.antiAlias,
        decoration: BoxDecoration(
          gradient: AppGradients.cover(gradientKey),
          borderRadius: BorderRadius.circular(22),
          boxShadow: const <BoxShadow>[
            BoxShadow(
              color: Color(0xF2000000),
              blurRadius: 44,
              offset: Offset(0, 22),
              spreadRadius: -24,
            ),
          ],
        ),
        child: Stack(
          fit: StackFit.expand,
          children: <Widget>[
            const DecoratedBox(
              decoration: BoxDecoration(gradient: AppGradients.mixCardShade),
            ),
            Positioned(
              top: 14,
              left: 16,
              child: Container(
                padding: const EdgeInsets.symmetric(
                  horizontal: 11,
                  vertical: 5,
                ),
                decoration: BoxDecoration(
                  color: const Color(0x730A0B14),
                  borderRadius: BorderRadius.circular(99),
                ),
                child: Text(
                  badge.toUpperCase(),
                  style: AppTypography.badge.copyWith(
                    fontSize: 10.5,
                    fontWeight: FontWeight.w700,
                    color: const Color(0xEBFFFFFF),
                  ),
                ),
              ),
            ),
            Padding(
              padding: const EdgeInsets.all(16),
              child: Column(
                mainAxisAlignment: MainAxisAlignment.end,
                crossAxisAlignment: CrossAxisAlignment.start,
                children: <Widget>[
                  Text(
                    title,
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                    style: AppTypography.mixTitle,
                  ),
                  const SizedBox(height: 7),
                  Text(
                    subtitle,
                    maxLines: 3,
                    overflow: TextOverflow.ellipsis,
                    style: AppTypography.caption.copyWith(
                      height: 1.4,
                      color: const Color(0xC7FFFFFF),
                    ),
                  ),
                  if (attribution != null) ...<Widget>[
                    const SizedBox(height: 7),
                    Text(
                      attribution!,
                      style: AppTypography.downloadMeta.copyWith(
                        color: AppColors.textSecondary,
                      ),
                    ),
                  ],
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }
}
