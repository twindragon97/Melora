// Apaga el temporizador del aviso «canal caído» para las pruebas de shell que
// no hablan del sincronizado (M19 C4c): las insignias de los shells hacen vivir
// la política de respaldo mientras hay sesión, y su aviso a los 3 minutos no
// debe dejar un temporizador real vivo al terminar la prueba. El sondeo del
// resumen ya lo apagan esas pruebas con `serverDownloadsPollSchedulerProvider`.

import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:melora_client/state/realtime_channel_controller.dart';

final List<Override> quietDownloadsSync = <Override>[
  realtimeSchedulerProvider.overrideWithValue((_, _) => () {}),
];
