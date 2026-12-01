// Arranque con sesión guardada y un almacén nativo LENTO en su primera
// llamada (M30 A2a, medido en el emulador el 2026-12-01): la primera operación
// contra el almacén seguro de Android tardó 10-12 s, la lectura del refresh
// token agotó su plazo de 5 s, `readRefreshToken` devolvió `null` y la app
// arrancó en «Connect to your server» con la sesión intacta en disco. Una
// lectura lenta no es una credencial ausente.

import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_secure_storage_platform_interface/flutter_secure_storage_platform_interface.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/auth/token_store.dart';

/// Como el canal nativo: atiende en serie, y la primera llamada paga una
/// inicialización que las siguientes ya no pagan.
class _SlowFirstCallPlatform extends FlutterSecureStoragePlatform {
  _SlowFirstCallPlatform(this.values, this.firstCallDelay);

  final Map<String, String> values;
  final Duration firstCallDelay;
  late final Future<void> _initialised = Future<void>.delayed(firstCallDelay);

  @override
  Future<String?> read({
    required String key,
    required Map<String, String> options,
  }) async {
    await _initialised;
    return values[key];
  }

  @override
  Future<void> write({
    required String key,
    required String value,
    required Map<String, String> options,
  }) async => values[key] = value;

  @override
  Future<bool> containsKey({
    required String key,
    required Map<String, String> options,
  }) async => values.containsKey(key);

  @override
  Future<void> delete({
    required String key,
    required Map<String, String> options,
  }) async => values.remove(key);

  @override
  Future<Map<String, String>> readAll({
    required Map<String, String> options,
  }) async => values;

  @override
  Future<void> deleteAll({required Map<String, String> options}) async =>
      values.clear();
}

void main() {
  const Duration timeout = Duration(milliseconds: 50);

  test(
    'una primera lectura más lenta que el plazo no pierde la sesión guardada',
    () async {
      FlutterSecureStoragePlatform.instance = _SlowFirstCallPlatform(
        <String, String>{
          'melora.refresh_token': 'token-guardado',
          'melora.session_resume_info':
              '{"server_url":"http://s","user_id":"u","username":"a","display_name":"A"}',
        },
        // Más que el plazo, menos que el plazo de lectura ampliado.
        const Duration(milliseconds: 120),
      );
      final SecureTokenStore store = SecureTokenStore(
        const FlutterSecureStorage(),
        timeout,
      );

      final String? refreshToken = await store.readRefreshToken();
      final SessionResumeInfo? info = await store.readResumeInfo();

      expect(refreshToken, 'token-guardado');
      expect(info?.userId, 'u');
    },
  );

  test('un almacén que no contesta nunca sigue acabando en null', () async {
    FlutterSecureStoragePlatform.instance = _SlowFirstCallPlatform(
      <String, String>{'melora.refresh_token': 'x'},
      const Duration(hours: 1),
    );
    final SecureTokenStore store = SecureTokenStore(
      const FlutterSecureStorage(),
      timeout,
    );

    expect(await store.readRefreshToken(), isNull);
  });
}
