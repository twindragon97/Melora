import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/admin_downloads_queue_repository.dart';
import '../domain/user.dart';
import 'session_controller.dart';

/// Resultado de una lectura de la cola junto con la sesión con que se pidió.
/// Riverpod conserva el valor anterior mientras recarga; con el sello la vista
/// sabe si ese valor es de la sesión actual sin llevar estado propio.
class AdminQueueReading {
  const AdminQueueReading({
    required this.serverUrl,
    required this.userId,
    required this.result,
  });

  final String? serverUrl;
  final String? userId;
  final AdminDownloadsQueueResult result;

  /// Si la lectura se hizo con esta sesión (servidor y usuario).
  bool isFor(String? serverUrl, String? userId) =>
      this.serverUrl == serverUrl && this.userId == userId;
}

/// Cola de descargas del servidor (`GET /admin/downloads/queue`). `autoDispose`:
/// la mantienen viva la entrada del perfil y la propia pantalla, y al salir de
/// las dos se descarta. Los fallos son valores de
/// [AdminDownloadsQueueResult], no `AsyncError`: reintentar lo decide la
/// persona. Invalidarla conserva el valor anterior mientras recarga.
final adminDownloadsQueueProvider =
    FutureProvider.autoDispose<AdminQueueReading>((Ref ref) async {
      // Solo la URL y el permiso: vigilar el estado entero relanzaba la
      // petición en cada refresco de token.
      final String? baseUrl = ref.watch(
        sessionControllerProvider.select((s) => s.server?.url),
      );
      // La cola es de la cuenta: cambiar solo de usuario la reconstruye.
      final String? userId = ref.watch(
        sessionControllerProvider.select((s) => s.user?.id),
      );
      // Sin `downloads.queue.read` la petición daría 403: ni se hace.
      final bool canRead = ref.watch(
        sessionControllerProvider.select(
          (s) => s.permissions.contains(Permission.downloadsQueueRead),
        ),
      );
      AdminQueueReading stamped(AdminDownloadsQueueResult result) =>
          AdminQueueReading(serverUrl: baseUrl, userId: userId, result: result);
      if (baseUrl == null) {
        return stamped(const AdminDownloadsQueueFailure());
      }
      if (!canRead) {
        return stamped(const AdminDownloadsQueueForbidden());
      }
      return stamped(
        await ref
            .watch(adminDownloadsQueueRepositoryProvider)
            .fetchQueue(baseUrl: baseUrl),
      );
    });
