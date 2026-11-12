/// Cifras de la instancia para la tarjeta del servidor. Se leen al abrir la
/// pantalla (autoDispose) y al reintentar (`ref.invalidate`); no se empujan en
/// vivo.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/server_stats_repository.dart';
import 'session_controller.dart';

final FutureProvider<ServerStatsResult> serverStatsProvider =
    FutureProvider.autoDispose<ServerStatsResult>((Ref ref) {
      final String? baseUrl = ref.watch(
        sessionControllerProvider.select((SessionState s) => s.server?.url),
      );
      if (baseUrl == null) {
        return const ServerStatsFailure();
      }
      return ref
          .watch(serverStatsRepositoryProvider)
          .fetchStats(baseUrl: baseUrl);
    });
