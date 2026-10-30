// Doble en memoria de `TokenStore` (ADR-0017, `token_store_test.dart` prueba
// el contrato real contra el doble oficial de `flutter_secure_storage`; este
// doble es para las pruebas de `SessionController`, que no deben depender de
// un canal de plataforma).

import 'package:melora_client/data/auth/token_store.dart';

class FakeTokenStore implements TokenStore {
  FakeTokenStore({String? initialRefreshToken})
    : _refreshToken = initialRefreshToken;

  String? _refreshToken;
  SessionResumeInfo? _resumeInfo;
  int clearCalls = 0;

  /// Cuando `true`, cada escritura devuelve `unavailable` sin guardar nada,
  /// como el doble oficial de `flutter_secure_storage` de
  /// `token_store_test.dart` simula un Linux sin `libsecret`.
  bool storageUnavailable = false;

  bool get hasRefreshToken => _refreshToken != null;
  SessionResumeInfo? get resumeInfo => _resumeInfo;

  @override
  Future<TokenStoreWriteResult> writeRefreshToken(String refreshToken) async {
    if (storageUnavailable) {
      return TokenStoreWriteResult.unavailable;
    }
    _refreshToken = refreshToken;
    return TokenStoreWriteResult.saved;
  }

  @override
  Future<String?> readRefreshToken() async => _refreshToken;

  @override
  Future<TokenStoreClearResult> clear() async {
    clearCalls++;
    _refreshToken = null;
    _resumeInfo = null;
    return TokenStoreClearResult.cleared;
  }

  @override
  Future<TokenStoreWriteResult> writeResumeInfo(SessionResumeInfo info) async {
    if (storageUnavailable) {
      return TokenStoreWriteResult.unavailable;
    }
    _resumeInfo = info;
    return TokenStoreWriteResult.saved;
  }

  @override
  Future<SessionResumeInfo?> readResumeInfo() async => _resumeInfo;

  // D-96 y D-97: no son credenciales, y **no** los borra `clear()`.
  String? _deviceId;
  String? _lastServerUrl;

  String? get deviceId => _deviceId;
  String? get lastServerUrl => _lastServerUrl;

  @override
  Future<String?> readDeviceId() async => _deviceId;

  @override
  Future<TokenStoreWriteResult> writeDeviceId(String deviceId) async {
    if (storageUnavailable) {
      return TokenStoreWriteResult.unavailable;
    }
    _deviceId = deviceId;
    return TokenStoreWriteResult.saved;
  }

  @override
  Future<String?> readLastServerUrl() async => _lastServerUrl;

  @override
  Future<TokenStoreWriteResult> writeLastServerUrl(String serverUrl) async {
    if (storageUnavailable) {
      return TokenStoreWriteResult.unavailable;
    }
    _lastServerUrl = serverUrl;
    return TokenStoreWriteResult.saved;
  }

  @override
  Future<void> clearLastServerUrl() async {
    _lastServerUrl = null;
  }
}
