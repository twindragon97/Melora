/// Lecturas de la pantalla «Server settings» (M24b C5). Cada una es un provider
/// propio para que el fallo de una no arrastre a la otra (06c). Se leen al
/// abrir (autoDispose) y al reintentar (`ref.invalidate`).
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/server_settings_repository.dart';
import 'session_controller.dart';

/// Días de retención del registro de auditoría; `null` si no se pudo leer.
final FutureProvider<int?> auditRetentionProvider =
    FutureProvider.autoDispose<int?>((Ref ref) {
      final String? baseUrl = ref.watch(
        sessionControllerProvider.select((SessionState s) => s.server?.url),
      );
      if (baseUrl == null) {
        return null;
      }
      return ref
          .watch(serverSettingsRepositoryProvider)
          .fetchAuditRetention(baseUrl: baseUrl);
    });

/// Estado del diario de seguridad; `null` si no se pudo leer.
final FutureProvider<SecurityJournalStatus?> securityJournalProvider =
    FutureProvider.autoDispose<SecurityJournalStatus?>((Ref ref) {
      final String? baseUrl = ref.watch(
        sessionControllerProvider.select((SessionState s) => s.server?.url),
      );
      if (baseUrl == null) {
        return null;
      }
      return ref
          .watch(serverSettingsRepositoryProvider)
          .fetchSecurityJournal(baseUrl: baseUrl);
    });
