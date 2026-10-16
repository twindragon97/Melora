// Doble en memoria de `ListenOutboxStore`. Contesta al instante: el real pone
// un `Timer` de plazo a cada operación, y las pruebas de widgets que montan el
// shell (la cola de escuchas lee su almacén al arrancar) no admiten un `Timer`
// pendiente al terminar.

import 'package:melora_client/data/auth/token_store.dart';

class FakeRecordStore extends ListenOutboxStore {
  final Map<String, String> _records = <String, String>{};

  @override
  Future<String?> readListenOutbox(String userId) async => _records[userId];

  @override
  Future<void> writeListenOutbox(String userId, String json) async {
    _records[userId] = json;
  }

  @override
  Future<void> deleteListenOutbox(String userId) async {
    _records.remove(userId);
  }
}
