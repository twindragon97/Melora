// Para pruebas que montan el perfil o los ajustes de escritorio sin querer
// hablar con el servidor: contesta de inmediato con un fallo, así no queda
// ninguna petición real ni temporizador pendiente.

import 'package:melora_client/data/api/server_stats_repository.dart';

class FakeServerStatsRepository implements ServerStatsRepository {
  @override
  Future<ServerStatsResult> fetchStats({required String baseUrl}) async =>
      const ServerStatsFailure();
}
