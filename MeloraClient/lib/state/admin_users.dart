import 'dart:typed_data';

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/admin_invitations_repository.dart';
import '../data/api/admin_users_repository.dart';
import '../data/api/profile_repository.dart' show ownAvatarRetry;
import 'session_controller.dart';

/// Lista real de cuentas (`GET /admin/users`). `autoDispose`: al salir de
/// Perfil y de la lista se descarta y la siguiente visita pregunta de nuevo.
/// Los fallos son valores de [AdminUsersResult], no `AsyncError`, así que
/// Riverpod no los reintenta por su cuenta: reintentar lo decide la persona.
final adminUsersProvider = FutureProvider.autoDispose<AdminUsersResult>((
  Ref ref,
) async {
  // Solo la URL: vigilar el estado entero relanzaba la petición en cada
  // refresco de token o recarga de permisos.
  final String? baseUrl = ref.watch(
    sessionControllerProvider.select((s) => s.server?.url),
  );
  if (baseUrl == null) {
    return const AdminUsersFailure();
  }
  return ref.watch(adminUsersRepositoryProvider).fetchUsers(baseUrl: baseUrl);
});

/// Invitaciones pendientes (`GET /admin/invitations`, `invitations.manage`).
/// Mismas reglas que [adminUsersProvider]: `autoDispose`, solo la URL del
/// estado de sesión, y los fallos son valores del resultado.
final adminInvitationsProvider =
    FutureProvider.autoDispose<PendingInvitationsResult>((Ref ref) async {
      final String? baseUrl = ref.watch(
        sessionControllerProvider.select((s) => s.server?.url),
      );
      if (baseUrl == null) {
        return const PendingInvitationsFailure();
      }
      return ref
          .watch(adminInvitationsRepositoryProvider)
          .fetchPending(baseUrl: baseUrl);
    });

/// Detalle de una cuenta (`GET /admin/users/{id}`). Se invalida tras cada
/// acción y ante un `409`; mientras recarga conserva el valor anterior.
final adminUserDetailProvider = FutureProvider.autoDispose
    .family<AdminUserDetailResult, String>((Ref ref, String userId) async {
      final String? baseUrl = ref.watch(
        sessionControllerProvider.select((s) => s.server?.url),
      );
      if (baseUrl == null) {
        return const AdminUserDetailFailure();
      }
      return ref
          .watch(adminUsersRepositoryProvider)
          .fetchUser(baseUrl: baseUrl, userId: userId);
    });

/// Foto de otra cuenta: la versión es parte de la clave, así que una foto
/// nueva se pide una vez. Se vacía al cerrar sesión
/// (`SessionController._clearUserScopedState`). Un 4xx no se reintenta.
final otherUserAvatarBytesProvider =
    FutureProvider.family<Uint8List?, ({String userId, String version})>((
      Ref ref,
      ({String userId, String version}) key,
    ) async {
      final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
      if (baseUrl == null) {
        return null;
      }
      return ref
          .read(adminUsersRepositoryProvider)
          .fetchAvatar(baseUrl: baseUrl, userId: key.userId);
    }, retry: ownAvatarRetry);
