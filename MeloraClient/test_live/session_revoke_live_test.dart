/// Cerrar **otra** sesión desde la app, contra el servidor real.
///
/// Existe por un fallo que encontró el owner el 2026-09-27 y que ninguna
/// prueba con dobles podía ver: tocó una sesión de su lista, desaparecieron
/// las dos filas, y en el servidor **no se revocó nada**. El `DELETE` se
/// rechazaba con `401 auth.token_invalid` —una rotación había sustituido el
/// access token mientras la petición iba de camino— y el interceptor tomaba
/// ese código por sesión muerta: ni reintentaba, ni avisaba, y de paso
/// borraba la credencial guardada.
///
/// La comprobación que importa aquí no es que la fila desaparezca de la
/// pantalla: es que **el servidor deje de listarla**. La lista se relee del
/// servidor, así que afirmar sobre ella es afirmar sobre el servidor.
///
/// Fichero aparte, y no dentro de `session_lifecycle_live_test.dart`, porque
/// necesita dos inicios de sesión y el servidor corta en el sexto por minuto
/// (ver la cabecera de aquel fichero).
///
///   flutter test test_live/session_revoke_live_test.dart \
///     --dart-define=MELORA_LIVE_USERNAME=`usuario` \
///     --dart-define=MELORA_LIVE_PASSWORD=`contraseña`
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/data/api/api_client.dart';
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/data/api/login_result.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/state/session_controller.dart';

import '../test/support/fake_token_store.dart';

const String _serverUrl = String.fromEnvironment(
  'MELORA_LIVE_SERVER_URL',
  defaultValue: 'http://localhost:8000',
);
const String _username = String.fromEnvironment('MELORA_LIVE_USERNAME');
const String _password = String.fromEnvironment('MELORA_LIVE_PASSWORD');

void main() {
  setUpAll(() {
    expect(
      _username.isNotEmpty && _password.isNotEmpty,
      isTrue,
      reason:
          'Faltan las credenciales. Ejecuta:\n'
          '  flutter test test_live/session_revoke_live_test.dart '
          '--dart-define=MELORA_LIVE_USERNAME=<usuario> '
          '--dart-define=MELORA_LIVE_PASSWORD=<contraseña>',
    );
  });

  test('cerrar otra sesión la revoca de verdad en el servidor', () async {
    final FakeTokenStore store = FakeTokenStore();
    final ProviderContainer container = ProviderContainer(
      overrides: [tokenStoreProvider.overrideWithValue(store)],
    );
    // Cerrar la sesión al terminar: estas pruebas inician sesión de verdad y
    // no deben dejar dispositivos fantasma en la lista del owner.
    addTearDown(() async {
      if (container.read(sessionControllerProvider).tokens != null) {
        await container.read(sessionControllerProvider.notifier).signOut();
      }
      container.dispose();
    });
    final SessionController controller = container.read(
      sessionControllerProvider.notifier,
    );

    // La sesión de "este dispositivo".
    await controller.connect(_serverUrl);
    await controller.signIn(
      username: _username,
      password: _password,
      rememberDevice: true,
    );
    expect(
      container.read(sessionControllerProvider).phase,
      ConnectionPhase.authenticated,
    );

    // Y otra, como si fuera otro aparato del owner.
    final AuthRepository directo = DioAuthRepository(
      createMeloraDio(platformName: LayoutResolver.platformName()),
    );
    final LoginResult otra = await directo.login(
      baseUrl: _serverUrl,
      username: _username,
      password: _password,
      rememberDevice: false,
      deviceName: 'Segundo dispositivo (prueba en vivo)',
    );
    expect(otra, isA<LoginSuccess>());
    final String idAjeno = (otra as LoginSuccess).response.sessionId;

    await controller.refreshActiveSessions();
    expect(
      container.read(sessionControllerProvider).activeSessions.map((Session s) => s.id),
      contains(idAjeno),
      reason: 'la segunda sesión no aparece en la lista del servidor',
    );

    // **El paso que reproduce el fallo.** Se refresca por fuera del
    // controlador, con la credencial que él tiene guardada: el servidor rota
    // y sustituye el access token de la sesión, así que el que el controlador
    // sigue teniendo en memoria no ha caducado pero **ya no existe**. Es el
    // estado exacto en el que quedó la app del owner cuando una petición se
    // cruzó con un refresco.
    //
    // Sin esto la prueba pasa con el fallo dentro: en una secuencia limpia el
    // token nunca está sustituido y el `DELETE` funciona por casualidad.
    final String? guardado = await store.readRefreshToken();
    expect(guardado, isNotNull);
    await directo.refresh(baseUrl: _serverUrl, refreshToken: guardado!);

    final bool revocada = await controller.revokeSession(idAjeno);

    expect(
      revocada,
      isTrue,
      reason: 'el servidor no confirmó la revocación',
    );
    // Lo que de verdad demuestra el caso: al releer del servidor, ya no está.
    expect(
      container.read(sessionControllerProvider).activeSessions.map((Session s) => s.id),
      isNot(contains(idAjeno)),
      reason: 'el servidor sigue listando una sesión que dijimos cerrar',
    );
    // Y la nuestra sigue viva: cerrar otra no puede cerrarnos a nosotros, que
    // es justo lo que parecía pasar cuando desaparecían las dos filas.
    final SessionState state = container.read(sessionControllerProvider);
    expect(state.phase, ConnectionPhase.authenticated);
    expect(state.activeSessions, isNotEmpty);
    expect(state.activeSessions.any((Session s) => s.isCurrent), isTrue);
    expect(store.hasRefreshToken, isTrue);

    await controller.signOut();
  });
}
