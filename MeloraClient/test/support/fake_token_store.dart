// Doble en memoria de `TokenStore` (ADR-0017, `token_store_test.dart` prueba
// el contrato real contra el doble oficial de `flutter_secure_storage`; este
// doble es para las pruebas de `SessionController`, que no deben depender de
// un canal de plataforma).

import 'package:melora_client/data/auth/token_store.dart';

class FakeTokenStore implements TokenStore {
  FakeTokenStore({String? initialRefreshToken})
    : _refreshToken = initialRefreshToken;

  String? _refreshToken;
  int clearCalls = 0;

  bool get hasRefreshToken => _refreshToken != null;

  @override
  Future<TokenStoreWriteResult> writeRefreshToken(String refreshToken) async {
    _refreshToken = refreshToken;
    return TokenStoreWriteResult.saved;
  }

  @override
  Future<String?> readRefreshToken() async => _refreshToken;

  @override
  Future<void> clear() async {
    clearCalls++;
    _refreshToken = null;
  }
}
