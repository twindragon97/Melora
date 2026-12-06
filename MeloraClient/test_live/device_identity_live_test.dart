/// Entrar dos veces desde el mismo aparato deja una sola sesión, de punta a
/// punta.
///
/// Evita que un mismo PC aparezca dos veces en la lista de dispositivos.
/// Esto comprueba, contra el servidor real y con el cliente real, que ya no
/// pasa: el identificador que genera la app sobrevive entre "arranques"
/// —contenedores distintos con el mismo almacén— y el servidor cierra la
/// sesión anterior de ese aparato al entrar.
///
/// Se usa la **cuenta de oyente**, no la del Owner, para no tocar las
/// sesiones reales de quien esté usando la instancia.
///
///   flutter test test_live/device_identity_live_test.dart \
///     --dart-define=MELORA_LIVE_LISTENER_USERNAME=`oyente` \
///     --dart-define=MELORA_LIVE_LISTENER_PASSWORD=`contraseña`
///
/// Un fichero por ejecución: el servidor corta en el sexto login por minuto.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/state/session_controller.dart';

import '../test/support/fake_token_store.dart';

const String _serverUrl = String.fromEnvironment(
  'MELORA_LIVE_SERVER_URL',
  defaultValue: 'http://localhost:8000',
);
const String _username = String.fromEnvironment(
  'MELORA_LIVE_LISTENER_USERNAME',
);
const String _password = String.fromEnvironment(
  'MELORA_LIVE_LISTENER_PASSWORD',
);

void main() {
  setUpAll(() {
    expect(
      _username.isNotEmpty && _password.isNotEmpty,
      isTrue,
      reason:
          'Faltan las credenciales de la cuenta de oyente. Créala con '
          '`melora create-user --role listener`.',
    );
  });

  test('dos arranques del mismo aparato dejan una sola sesión viva', () async {
    // El mismo almacén para los dos contenedores: es lo que hace que sean
    // "el mismo aparato" y no dos. Si el identificador se regenerara en
    // cada arranque, esta prueba vería dos sesiones.
    final FakeTokenStore store = FakeTokenStore();

    Future<ProviderContainer> arrancar() async {
      final ProviderContainer container = ProviderContainer(
        overrides: [tokenStoreProvider.overrideWithValue(store)],
      );
      final SessionController controller = container.read(
        sessionControllerProvider.notifier,
      );
      await controller.connect(_serverUrl);
      await controller.signIn(
        username: _username,
        password: _password,
        rememberDevice: true,
      );
      return container;
    }

    final ProviderContainer primero = await arrancar();
    expect(
      store.deviceId,
      isNotNull,
      reason: 'el primer arranque debe crear y guardar el identificador',
    );
    final String? identificador = store.deviceId;
    final String? sesionAnterior = primero
        .read(sessionControllerProvider)
        .tokens
        ?.sessionId;
    expect(sesionAnterior, isNotNull);
    primero.dispose();

    final ProviderContainer segundo = await arrancar();
    addTearDown(() async {
      if (segundo.read(sessionControllerProvider).tokens != null) {
        await segundo.read(sessionControllerProvider.notifier).signOut();
      }
      segundo.dispose();
    });

    expect(
      store.deviceId,
      identificador,
      reason: 'el identificador no puede cambiar entre arranques',
    );

    final List<Session> sesiones = segundo
        .read(sessionControllerProvider)
        .activeSessions;

    // Se afirma sobre **la sesión concreta**, no sobre cuántas hay. Contar
    // parecía más directo y era frágil: esta instancia es real y puede
    // arrastrar sesiones de otras pruebas o de otros aparatos, así que un
    // recuento fallaría por motivos que no tienen nada que ver con la
    // identidad del dispositivo.
    expect(
      sesiones.map((Session s) => s.id),
      isNot(contains(sesionAnterior)),
      reason:
          'el servidor debía cerrar la sesión anterior de este mismo aparato',
    );
    expect(
      sesiones.where((Session s) => s.isCurrent),
      hasLength(1),
      reason: 'la sesión de ahora sí tiene que estar, y una sola vez',
    );
  });
}
