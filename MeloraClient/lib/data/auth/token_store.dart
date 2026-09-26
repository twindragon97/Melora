/// Único punto de la app que conoce `flutter_secure_storage`
/// (`docs/decisions/0017-meloraclient-credential-storage.md` punto 3).
/// Nadie fuera de `lib/data/auth/` toca el almacenamiento seguro del
/// sistema; lo comprueba
/// `test/architecture/secure_storage_confinement_test.dart`, con el mismo
/// patrón que `dio_confinement_test.dart` confina `dio` a `lib/data/api/`.
///
/// Solo persiste el **refresh token** (ADR-0017 punto 2): el access token
/// vive únicamente en memoria, en `SessionState.tokens`, y nunca pasa por
/// aquí.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';

/// Resultado de intentar escribir en el almacén seguro. La ausencia de
/// almacén se detecta **al usarlo**, no con una comprobación previa
/// (ADR-0017 punto 5): una comprobación por separado podría desincronizarse
/// de la escritura real, y la escritura es la única prueba fiable de que se
/// puede escribir.
enum TokenStoreWriteResult {
  /// Se guardó de verdad en el almacén seguro del sistema.
  saved,

  /// El almacén seguro no está disponible en esta plataforma o entorno (por
  /// ejemplo, un Linux sin `libsecret`). No se ha escrito nada: **nunca** se
  /// cae a un fichero en claro, ni a uno cifrado con una clave que viva en
  /// la misma máquina (ADR-0017 punto 4, decisión del owner en
  /// `docs/specifications/m4-sessions.md` §11, pregunta P4).
  unavailable,
}

const String _refreshTokenKey = 'melora.refresh_token';

/// La única puerta al almacenamiento seguro. `SessionController` (M4 paso 8)
/// la usa para persistir el refresh token cuando "Remember this device" está
/// marcado, y para borrarlo en logout, en revocación y cuando
/// `SessionInterceptor` detecta que la sesión ha muerto (ADR-0017 punto 6).
abstract class TokenStore {
  /// Persiste [refreshToken]. Nunca lanza: si el almacén seguro no existe o
  /// rechaza la escritura, devuelve [TokenStoreWriteResult.unavailable] en
  /// vez de propagar la excepción del backend nativo.
  Future<TokenStoreWriteResult> writeRefreshToken(String refreshToken);

  /// El refresh token guardado, o `null` si no hay ninguno, o si el almacén
  /// no está disponible. Nunca lanza.
  Future<String?> readRefreshToken();

  /// Borra el refresh token guardado, si lo hay. Nunca lanza: si no hay
  /// nada que borrar, o el almacén no está disponible, no hay nada que
  /// hacer.
  Future<void> clear();
}

/// Implementación real, respaldada por `flutter_secure_storage`: Keystore en
/// Android, DPAPI en Windows, Keychain en iOS/macOS, Secret Service/
/// `libsecret` en Linux (ADR-0017).
///
/// El [FlutterSecureStorage] inyectable existe solo para que
/// `FlutterSecureStorage.setMockInitialValues` (el doble de pruebas oficial
/// del propio paquete) pueda sustituir la plataforma nativa en pruebas: lo
/// que la batería de pruebas verifica es el contrato de esta clase, no el
/// almacén nativo de cada sistema operativo (ADR-0017, consecuencias).
class SecureTokenStore implements TokenStore {
  SecureTokenStore([FlutterSecureStorage? storage])
    : _storage = storage ?? const FlutterSecureStorage();

  final FlutterSecureStorage _storage;

  @override
  Future<TokenStoreWriteResult> writeRefreshToken(String refreshToken) async {
    try {
      await _storage.write(key: _refreshTokenKey, value: refreshToken);
      return TokenStoreWriteResult.saved;
    } catch (_) {
      // Sin detalle del motivo a propósito: describir el fallo del backend
      // nativo es el primer paso hacia registrar, sin querer, algo que se
      // acerque al secreto o a quién lo tiene. Un aviso genérico basta para
      // operar (ADR-0017 punto 7: nada de esto viaja a los logs con más
      // detalle que "no se pudo guardar").
      return TokenStoreWriteResult.unavailable;
    }
  }

  @override
  Future<String?> readRefreshToken() async {
    try {
      return await _storage.read(key: _refreshTokenKey);
    } catch (_) {
      return null;
    }
  }

  @override
  Future<void> clear() async {
    try {
      await _storage.delete(key: _refreshTokenKey);
    } catch (_) {
      // Nada que borrar si el almacén no está disponible.
    }
  }
}

/// Una única instancia para toda la app, igual que `authRepositoryProvider`.
final Provider<TokenStore> tokenStoreProvider = Provider<TokenStore>((
  Ref ref,
) {
  return SecureTokenStore();
});
