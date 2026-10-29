// `ImportSync` sin red: las pruebas de pantallas que sólo leen
// `importSyncProvider` (Descargas, M20 C5b) no deben lanzar `?active=true`.

import 'package:melora_client/state/import_sync.dart';

class InertImportSync extends ImportSync {
  @override
  ImportSyncState build() => const ImportSyncState();
}
