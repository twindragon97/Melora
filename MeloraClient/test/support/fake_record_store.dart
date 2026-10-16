// Doble en memoria de `SecureRecordStore`. Contesta al instante: el real pone
// un `Timer` de plazo a cada operación, y las pruebas de widgets que montan el
// shell (la cola de escuchas lee su almacén al arrancar) no admiten un `Timer`
// pendiente al terminar.

import 'package:melora_client/data/auth/token_store.dart';

class FakeRecordStore extends SecureRecordStore {
  final Map<String, String> _records = <String, String>{};

  @override
  Future<String?> read(String key) async => _records[key];

  @override
  Future<void> write(String key, String value) async {
    _records[key] = value;
  }

  @override
  Future<void> delete(String key) async {
    _records.remove(key);
  }
}
