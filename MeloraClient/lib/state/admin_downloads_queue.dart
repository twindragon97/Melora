import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/admin_downloads_queue_repository.dart';
import '../domain/user.dart';
import 'session_controller.dart';

/// Cola de descargas del servidor (`GET /admin/downloads/queue`). `autoDispose`:
/// la mantienen viva la entrada del perfil y la propia pantalla, y al salir de
/// las dos se descarta. Los fallos son valores de
/// [AdminDownloadsQueueResult], no `AsyncError`: reintentar lo decide la
/// persona. Invalidarla conserva el valor anterior mientras recarga.
final adminDownloadsQueueProvider =
    FutureProvider.autoDispose<AdminDownloadsQueueResult>((Ref ref) async {
      // Solo la URL y el permiso: vigilar el estado entero relanzaba la
      // petición en cada refresco de token.
      final String? baseUrl = ref.watch(
        sessionControllerProvider.select((s) => s.server?.url),
      );
      // La cola es de la cuenta: cambiar solo de usuario la reconstruye.
      ref.watch(sessionControllerProvider.select((s) => s.user?.id));
      // Sin `downloads.queue.read` la petición daría 403: ni se hace.
      final bool canRead = ref.watch(
        sessionControllerProvider.select(
          (s) => s.permissions.contains(Permission.downloadsQueueRead),
        ),
      );
      if (baseUrl == null) {
        return const AdminDownloadsQueueFailure();
      }
      if (!canRead) {
        return const AdminDownloadsQueueForbidden();
      }
      return ref
          .watch(adminDownloadsQueueRepositoryProvider)
          .fetchQueue(baseUrl: baseUrl);
    });
