/// Estado de las copias de seguridad para la pantalla Storage (M25 P8).
///
/// Se lee al abrir la pantalla (autoDispose) y al reintentar o sondear
/// (`ref.invalidate`).
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/backup_status_repository.dart';
import 'session_controller.dart';

final FutureProvider<BackupStatusResult> backupStatusProvider =
    FutureProvider.autoDispose<BackupStatusResult>((Ref ref) {
      final String? baseUrl = ref.watch(
        sessionControllerProvider.select((SessionState s) => s.server?.url),
      );
      if (baseUrl == null) {
        return const BackupStatusFailure();
      }
      return ref
          .watch(backupStatusRepositoryProvider)
          .fetchStatus(baseUrl: baseUrl);
    });
