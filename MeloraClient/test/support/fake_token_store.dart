// Doble en memoria de `TokenStore` (`token_store_test.dart` prueba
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

  /// Fallos selectivos: a diferencia de [storageUnavailable], solo
  /// afectan a una de las dos escrituras.
  bool failRefreshTokenWrites = false;
  bool failResumeInfoWrites = false;

  /// Si no es `null`, `clear()` no borra nada y devuelve esto.
  TokenStoreClearResult? forcedClearResult;

  /// Orden en que llegaron las operaciones de escritura y borrado.
  final List<String> operations = <String>[];

  /// Se espera al final de cada operación, ya aplicada y antes de devolver:
  /// permite que `changeServer` ocurra mientras quien llama sigue esperando.
  Future<void> Function(String operation)? duringOperation;

  @override
  Future<TokenStoreWriteResult> writeRefreshToken(String refreshToken) async {
    operations.add('writeRefreshToken');
    final bool fails = storageUnavailable || failRefreshTokenWrites;
    if (!fails) {
      _refreshToken = refreshToken;
    }
    await duringOperation?.call('writeRefreshToken');
    return fails
        ? TokenStoreWriteResult.unavailable
        : TokenStoreWriteResult.saved;
  }

  @override
  Future<String?> readRefreshToken() async => _refreshToken;

  @override
  Future<TokenStoreClearResult> clear() async {
    clearCalls++;
    operations.add('clear');
    final TokenStoreClearResult result =
        forcedClearResult ?? TokenStoreClearResult.cleared;
    if (forcedClearResult == null) {
      _refreshToken = null;
      _resumeInfo = null;
    }
    await duringOperation?.call('clear');
    return result;
  }

  @override
  Future<TokenStoreWriteResult> writeResumeInfo(SessionResumeInfo info) async {
    operations.add('writeResumeInfo');
    final bool fails = storageUnavailable || failResumeInfoWrites;
    if (!fails) {
      _resumeInfo = info;
    }
    await duringOperation?.call('writeResumeInfo');
    return fails
        ? TokenStoreWriteResult.unavailable
        : TokenStoreWriteResult.saved;
  }

  @override
  Future<SessionResumeInfo?> readResumeInfo() async => _resumeInfo;

  /// Si es `true`, el almacén «no contesta»: `readStoredSession` devuelve
  /// `StoredSessionUnreadable`.
  bool unresponsive = false;

  @override
  Future<StoredSessionRead> readStoredSession() async {
    if (unresponsive) {
      return const StoredSessionUnreadable();
    }
    // Pasa por las lecturas públicas para que los dobles que las sobrescriben
    // (esperas, fallos) sigan mandando en el arranque.
    final String? token = await readRefreshToken();
    final SessionResumeInfo? info = await readResumeInfo();
    if (token == null || info == null) {
      return const StoredSessionAbsent();
    }
    return StoredSessionFound(refreshToken: token, resumeInfo: info);
  }

  // El identificador del aparato y la última dirección: no son credenciales,
  // y **no** los borra `clear()`.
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
