// Apaga el temporizador del aviso «canal caído» para las pruebas de shell que
// no hablan del sincronizado (M19 C4c): las insignias de los shells hacen vivir
// la política de respaldo mientras hay sesión, y su aviso a los 3 minutos no
// debe dejar un temporizador real vivo al terminar la prueba. El sondeo del
// resumen ya lo apagan esas pruebas con `serverDownloadsPollSchedulerProvider`.

import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:melora_client/data/api/downloads_repository.dart';
import 'package:melora_client/data/api/downloads_responses.dart';
import 'package:melora_client/data/api/mixes_repository.dart';
import 'package:melora_client/state/mixes_providers.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/state/server_downloads_controller.dart';

final List<Override> quietDownloadsSync = <Override>[
  realtimeSchedulerProvider.overrideWithValue((_, _) => () {}),
  // Home pide los mixes: sin esto llamaría al Dio real (M23b C2).
  mixesProvider.overrideWith((ref) async => const <MixSummary>[]),
  // Y los Quick picks (M23b C5).
  homeRecommendationsProvider.overrideWith(
    (ref) async => HomeRecommendations.empty,
  ),
];

/// Lista vacía para las pruebas de páginas de lista: la superposición del
/// almacén mantiene vivo el lector de `view=rows` (M19 C8a-2) y sin doble
/// llamaría al Dio real.
class EmptyDownloadRows implements DownloadRowsRepository {
  @override
  Future<DownloadListResult> listDownloadRows({
    required String baseUrl,
  }) async => const DownloadListSuccess(
    DownloadListResponse(
      items: <DownloadInfoResponse>[],
      rows: <DownloadListRow>[],
    ),
  );

  @override
  Future<DownloadSummaryResult> listDownloadSummary({
    required String baseUrl,
  }) async => const DownloadSummarySuccess(DownloadRowsSummary());
}

/// Quieta el sincronizado de descargas que la superposición del almacén hace
/// vivir en cualquier lista montada: política sin temporizador, lector de filas
/// vacío y sondeo que no programa nada.
final List<Override> quietDownloadRowsReader = <Override>[
  ...quietDownloadsSync,
  downloadRowsRepositoryProvider.overrideWithValue(EmptyDownloadRows()),
  serverDownloadsPollSchedulerProvider.overrideWithValue((_, _) {}),
];
