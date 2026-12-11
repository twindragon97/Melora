import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../app/theme/app_gradients.dart';
import '../app/theme/app_typography.dart';
import '../state/own_avatar.dart';
import '../state/session_controller.dart';

/// Margen sobre el ancho en píxeles físicos: cubre fotos apaisadas hasta 2:1.
const double _widthHeadroom = 2;

/// Avatar circular del usuario: la foto si hay [imageBytes], y si no (o si no
/// se puede decodificar) la inicial sobre el degradado del perfil.
class UserAvatar extends StatelessWidget {
  const UserAvatar({
    required this.name,
    this.size = 62,
    this.imageBytes,
    this.gradient,
    this.initialStyle,
    super.key,
  });

  final String name;
  final double size;
  final Uint8List? imageBytes;

  /// Fondo de la inicial cuando no hay foto; por defecto el del perfil.
  final Gradient? gradient;

  /// Estilo de la inicial; por defecto el del perfil, proporcional a [size].
  final TextStyle? initialStyle;

  @override
  Widget build(BuildContext context) {
    final Widget initial = Container(
      width: size,
      height: size,
      alignment: Alignment.center,
      decoration: BoxDecoration(
        shape: BoxShape.circle,
        gradient: gradient ?? AppGradients.avatarProfile,
      ),
      child: Text(
        name.isEmpty ? '' : name[0].toUpperCase(),
        style:
            initialStyle ??
            AppTypography.coverInitials.copyWith(fontSize: size * 0.37),
      ),
    );
    final Uint8List? bytes = imageBytes;
    if (bytes == null) {
      return initial;
    }
    // Sin esto la foto (hasta 2 MiB y miles de px) se decodifica entera para
    // pintar un círculo de decenas de px. Solo se fija UNA dimensión: con las
    // dos, Flutter reescala a ese tamaño exacto sin respetar la proporción y
    // `BoxFit.cover` no podría recortar (la vista previa saldría aplastada).
    // Se fija el ancho con margen ([_widthHeadroom]) para que en una foto
    // apaisada el lado corto siga cubriendo el círculo sin ampliarse.
    final int pixels =
        (size * MediaQuery.devicePixelRatioOf(context) * _widthHeadroom)
            .round();
    return ClipOval(
      child: Image.memory(
        bytes,
        width: size,
        height: size,
        cacheWidth: pixels,
        fit: BoxFit.cover,
        gaplessPlayback: true,
        excludeFromSemantics: true,
        errorBuilder: (_, _, _) => initial,
      ),
    );
  }
}

/// [UserAvatar] del usuario de la sesión, con su foto si tiene.
class CurrentUserAvatar extends ConsumerWidget {
  const CurrentUserAvatar({
    required this.name,
    this.size = 62,
    this.gradient,
    this.initialStyle,
    super.key,
  });

  final String name;
  final double size;
  final Gradient? gradient;
  final TextStyle? initialStyle;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final String? version = ref.watch(
      sessionControllerProvider.select(
        (SessionState s) => s.user?.avatarVersion,
      ),
    );
    final Uint8List? bytes = version == null
        ? null
        : ref.watch(ownAvatarBytesProvider(version)).value;
    return UserAvatar(
      name: name,
      size: size,
      imageBytes: bytes,
      gradient: gradient,
      initialStyle: initialStyle,
    );
  }
}
