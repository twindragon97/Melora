// Doble en memoria de `PlaylistViewSortStore`. Contesta al instante (el real
// pone un `Timer` de plazo) y permite simular fallos de lectura y escritura.

import 'package:melora_client/data/auth/token_store.dart';

class FakePlaylistViewSortStore extends PlaylistViewSortStore {
  final Map<String, String> records = <String, String>{};
  Object? readError;
  Object? writeError;
  int writes = 0;

  @override
  Future<String?> read(String userId) async {
    if (readError != null) {
      throw readError!;
    }
    return records[userId];
  }

  @override
  Future<void> write(String userId, String json) async {
    writes++;
    if (writeError != null) {
      throw writeError!;
    }
    records[userId] = json;
  }
}
