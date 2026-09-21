import 'package:flutter/widgets.dart';

import '../app/theme/app_typography.dart';

/// Tamaños de botón del prototipo. Son tres, con alto, radio y texto propios,
/// y no hay tamaños intermedios.
enum ButtonSize {
  /// 54 px y radio 16: los botones de las pantallas de acceso (M:L80, L121).
  large(height: 54, radius: 16, horizontalPadding: 22),

  /// 50 px y radio 15: Play del detalle, acción de una subvista, Last.fm
  /// (M:L340, L615, L671).
  medium(height: 50, radius: 15, horizontalPadding: 20),

  /// Píldora de 46 px: llamadas a la acción de un estado vacío (M:L302).
  pill(height: 46, radius: 99, horizontalPadding: 22),

  /// Píldora pequeña de 36 px: "Open", "Clear", "Change" (M:L544, L767).
  small(height: 36, radius: 99, horizontalPadding: 14);

  const ButtonSize({
    required this.height,
    required this.radius,
    required this.horizontalPadding,
  });

  final double height;
  final double radius;
  final double horizontalPadding;

  TextStyle get textStyle => switch (this) {
    ButtonSize.large => AppTypography.buttonLarge,
    ButtonSize.medium => AppTypography.button,
    ButtonSize.pill => AppTypography.button.copyWith(fontSize: 14),
    ButtonSize.small => AppTypography.buttonSmall.copyWith(
      fontSize: 12,
      letterSpacing: 0,
    ),
  };
}
