// Dobles de `/admin/status/storage` y `/admin/status/lastfm-cache` para pruebas
// que construyen la pantalla Storage o el hub sin querer red real (M24b C2).

import 'package:melora_client/data/api/backup_status_repository.dart';
import 'package:melora_client/data/api/lastfm_cache_repository.dart';
import 'package:melora_client/data/api/server_settings_repository.dart';
import 'package:melora_client/data/api/server_storage_repository.dart';

class FakeServerStorageRepository implements ServerStorageRepository {
  @override
  Future<ServerStorageReading?> fetchStorage({required String baseUrl}) async =>
      null;
}

class FakeLastfmCacheRepository implements LastfmCacheRepository {
  @override
  Future<LastfmCacheResult> fetchUsage({required String baseUrl}) async =>
      const LastfmCacheFailure();
}

/// Doble del estado de copias (M25 P8). Hace falta en CUALQUIER prueba que
/// construya la pantalla Storage: sin el, el repositorio real lanza una
/// peticion dentro de `fake_async` y la prueba revienta en vez de fallar
/// limpiamente, que es como se colo en la prueba de humo.
class FakeBackupStatusRepository implements BackupStatusRepository {
  @override
  Future<BackupStatusResult> fetchStatus({required String baseUrl}) async =>
      const BackupStatusFailure();
}

/// Doble de los ajustes de servidor (M24b C5): nada que leer, nada que cambiar.
class FakeServerSettingsRepository implements ServerSettingsRepository {
  @override
  Future<int?> fetchAuditRetention({required String baseUrl}) async => null;

  @override
  Future<SecurityJournalStatus?> fetchSecurityJournal({
    required String baseUrl,
  }) async => null;

  @override
  Future<RetentionChangeResult> changeAuditRetention({
    required String baseUrl,
    required int days,
  }) async => const RetentionChangeFailure(reachedServer: false);
}
