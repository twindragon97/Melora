import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../app/theme/app_gradients.dart';
import '../app/theme/app_typography.dart';
import '../data/api/profile_repository.dart';
import '../state/session_controller.dart';

/// Avatar circular del usuario: la foto si hay [imageBytes], y si no (o si no
/// se puede decodificar) la inicial sobre el degradado del perfil.
class UserAvatar extends StatelessWidget {
  const UserAvatar({
    required this.name,
    this.size = 62,
    this.imageBytes,
    super.key,
  });

  final String name;
  final double size;
  final Uint8List? imageBytes;

  @override
  Widget build(BuildContext context) {
    final Widget initial = Container(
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
    final Uint8List? bytes = imageBytes;
    if (bytes == null) {
      return initial;
    }
    // Sin esto la foto (hasta 2 MiB y miles de px) se decodifica entera para
    // pintar un círculo de decenas de px.
    final int pixels = (size * MediaQuery.devicePixelRatioOf(context)).round();
    return ClipOval(
      child: Image.memory(
        bytes,
        width: size,
        height: size,
        cacheWidth: pixels,
        cacheHeight: pixels,
        fit: BoxFit.cover,
        gaplessPlayback: true,
        excludeFromSemantics: true,
        errorBuilder: (_, _, _) => initial,
      ),
    );
  }
}

/// Foto privada del usuario con sesión: `GET /me/avatar` con la autenticación
/// de la sesión, una vez por versión (la versión es la clave de caché).
///
/// No es `autoDispose`: el héroe y la fila de ajustes se montan y desmontan al
/// navegar y volverían a pedir la foto (parpadeo). En su lugar
/// `SessionController._clearUserScopedState` lo invalida al cerrar sesión o
/// cambiar de cuenta. Un fallo que no sea 404 queda como `AsyncError` y
/// Riverpod lo reintenta solo con su retroceso por defecto; mientras tanto la
/// interfaz muestra la inicial.
final ownAvatarBytesProvider = FutureProvider.family<Uint8List?, String>((
  Ref ref,
  String version,
) async {
  final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
  if (baseUrl == null) {
    return null;
  }
  return ref.read(profileRepositoryProvider).fetchAvatar(baseUrl: baseUrl);
});

/// [UserAvatar] del usuario de la sesión, con su foto si tiene.
class CurrentUserAvatar extends ConsumerWidget {
  const CurrentUserAvatar({required this.name, this.size = 62, super.key});

  final String name;
  final double size;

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
    return UserAvatar(name: name, size: size, imageBytes: bytes);
  }
}
