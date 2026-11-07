import 'dart:typed_data';

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/profile_repository.dart';
import 'session_controller.dart';

/// Foto privada del usuario con sesión: `GET /me/avatar` con la autenticación
/// de la sesión, una vez por versión (la versión es la clave de caché).
///
/// No es `autoDispose`: el héroe y la fila de ajustes se montan y desmontan al
/// navegar y volverían a pedir la foto (parpadeo). En su lugar
/// `SessionController._clearUserScopedState` lo invalida al cerrar sesión o
/// cambiar de cuenta. Un fallo que no sea 404 queda como `AsyncError` y
/// Riverpod lo reintenta según [ownAvatarRetry]; mientras tanto la interfaz
/// muestra la inicial.
final ownAvatarBytesProvider = FutureProvider.family<Uint8List?, String>((
  Ref ref,
  String version,
) async {
  final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
  if (baseUrl == null) {
    return null;
  }
  return ref.read(profileRepositoryProvider).fetchAvatar(baseUrl: baseUrl);
}, retry: ownAvatarRetry);
