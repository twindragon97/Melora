/// Los dos bloques de la pantalla Storage que no vienen de `/server/stats`
/// (que alimenta «Library», ver `serverStatsProvider`). Cada uno es un
/// provider propio para que uno que falle no arrastre a los otros (03b).
///
/// Se leen al abrir la pantalla (autoDispose) y al reintentar
/// (`ref.invalidate`).
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/lastfm_cache_repository.dart';
import '../data/api/server_storage_repository.dart';
import 'session_controller.dart';

/// `null` si el servidor no pudo medir el disco.
final FutureProvider<ServerStorageReading?> serverDiskProvider =
    FutureProvider.autoDispose<ServerStorageReading?>((Ref ref) {
      final String? baseUrl = ref.watch(
        sessionControllerProvider.select((SessionState s) => s.server?.url),
      );
      if (baseUrl == null) {
        return null;
      }
      return ref
          .watch(serverStorageRepositoryProvider)
          .fetchStorage(baseUrl: baseUrl);
    });

final FutureProvider<LastfmCacheResult> lastfmCacheProvider =
    FutureProvider.autoDispose<LastfmCacheResult>((Ref ref) {
      final String? baseUrl = ref.watch(
        sessionControllerProvider.select((SessionState s) => s.server?.url),
      );
      if (baseUrl == null) {
        return const LastfmCacheFailure();
      }
      return ref
          .watch(lastfmCacheRepositoryProvider)
          .fetchUsage(baseUrl: baseUrl);
    });
