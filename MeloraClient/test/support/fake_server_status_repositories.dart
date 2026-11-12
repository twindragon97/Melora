// Dobles de `/admin/status/storage` y `/admin/status/lastfm-cache` para pruebas
// que construyen la pantalla Storage o el hub sin querer red real (M24b C2).

import 'package:melora_client/data/api/lastfm_cache_repository.dart';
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
