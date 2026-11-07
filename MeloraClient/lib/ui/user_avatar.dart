import 'package:flutter/material.dart';

import '../app/theme/app_gradients.dart';
import '../app/theme/app_typography.dart';

/// Avatar circular del usuario: la inicial sobre el degradado del perfil.
///
/// Costura para la foto: el servidor aún no tiene avatar. Cuando exista, este
/// es el único sitio que debe aceptar la imagen y pintarla en lugar de la
/// inicial.
class UserAvatar extends StatelessWidget {
  const UserAvatar({required this.name, this.size = 62, super.key});

  final String name;
  final double size;

  @override
  Widget build(BuildContext context) {
    return Container(
      width: size,
      height: size,
      alignment: Alignment.center,
      decoration: BoxDecoration(
        shape: BoxShape.circle,
        gradient: AppGradients.avatarProfile,
      ),
      child: Text(
        name.isEmpty ? '' : name[0].toUpperCase(),
        style: AppTypography.coverInitials.copyWith(fontSize: size * 0.37),
      ),
    );
  }
}
