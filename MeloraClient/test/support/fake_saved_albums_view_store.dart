// Doble en memoria de `SavedAlbumsViewStore` (contesta al instante; el real pone
// un `Timer` de plazo).

import 'package:melora_client/data/auth/token_store.dart';

class FakeSavedAlbumsViewStore extends SavedAlbumsViewStore {
  final Map<String, String> records = <String, String>{};

  @override
  Future<String?> read(String userId) async => records[userId];

  @override
  Future<void> write(String userId, String json) async {
    records[userId] = json;
  }
}
