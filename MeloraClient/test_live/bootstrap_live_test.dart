/// Los permisos que la app recibe son los que el servidor decide (M5 §4).
///
/// **La prueba que demuestra M5 entero es la segunda**: una cuenta Listener
/// real entra y la app se queda sin un solo permiso de administración. Con
/// dobles esto no prueba nada -- el doble devuelve lo que le pidas --, así
/// que tiene que ser contra el servidor de verdad y con dos cuentas de
/// verdad.
///
/// Necesita **las dos cuentas** de la instancia:
///
///   flutter test test_live/bootstrap_live_test.dart \
///     --dart-define=MELORA_LIVE_USERNAME=`owner` \
///     --dart-define=MELORA_LIVE_PASSWORD=`contraseña` \
///     --dart-define=MELORA_LIVE_LISTENER_USERNAME=`oyente` \
///     --dart-define=MELORA_LIVE_LISTENER_PASSWORD=`contraseña`
///
/// La cuenta de oyente se crea desde el servidor con
/// `melora create-user --role listener` (M5 §11, P1).
///
/// Un fichero por ejecución: el servidor corta en el sexto login por minuto.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/state/session_controller.dart';

import '../test/support/fake_token_store.dart';

const String _serverUrl = String.fromEnvironment(
  'MELORA_LIVE_SERVER_URL',
  defaultValue: 'http://localhost:8000',
);
const String _ownerUsername = String.fromEnvironment('MELORA_LIVE_USERNAME');
const String _ownerPassword = String.fromEnvironment('MELORA_LIVE_PASSWORD');
const String _listenerUsername = String.fromEnvironment(
  'MELORA_LIVE_LISTENER_USERNAME',
);
const String _listenerPassword = String.fromEnvironment(
  'MELORA_LIVE_LISTENER_PASSWORD',
);

/// Los permisos que **ninguna** cuenta de oyente puede traer. Se nombran uno
/// a uno en vez de comparar tamaños: un fallo que ampliara el paquete de
/// Listener en el servidor pasaría una comprobación de longitud si alguien
/// actualizara también el número, y no pasaría ésta.
const List<Permission> _soloAdministracion = <Permission>[
  Permission.usersRead,
  Permission.usersManage,
  Permission.usersDelete,
  Permission.usersRolesAssign,
  Permission.usersRolesAssignAdmin,
  Permission.invitationsManage,
  Permission.serverSettingsRead,
  Permission.serverSettingsManage,
  Permission.serverStatusRead,
  Permission.providersCredentialsManage,
  Permission.serverMaintenanceRun,
  Permission.auditRead,
  Permission.downloadsQueueRead,
  Permission.downloadsQueueManage,
  Permission.downloadsSettingsManage,
  Permission.catalogCorrect,
  Permission.mediaDelete,
  Permission.ownerTransfer,
];

void main() {
  setUpAll(() {
    expect(
      _ownerUsername.isNotEmpty && _ownerPassword.isNotEmpty,
      isTrue,
      reason: 'Faltan las credenciales del Owner (ver la cabecera del fichero).',
    );
    expect(
      _listenerUsername.isNotEmpty && _listenerPassword.isNotEmpty,
      isTrue,
      reason:
          'Faltan las credenciales de la cuenta de oyente. Créala con '
          '`melora create-user --role listener` (M5 §11, P1): sin una segunda '
          'cuenta, que la autorización funcione no se puede comprobar.',
    );
  });

  Future<SessionState> entrar(String username, String password) async {
    final FakeTokenStore store = FakeTokenStore();
    final ProviderContainer container = ProviderContainer(
      overrides: [tokenStoreProvider.overrideWithValue(store)],
    );
    addTearDown(() async {
      if (container.read(sessionControllerProvider).tokens != null) {
        await container.read(sessionControllerProvider.notifier).signOut();
      }
      container.dispose();
    });

    final SessionController controller = container.read(
      sessionControllerProvider.notifier,
    );
    await controller.connect(_serverUrl);
    await controller.signIn(
      username: username,
      password: password,
      rememberDevice: false,
    );
    return container.read(sessionControllerProvider);
  }

  test('el Owner recibe el catálogo entero', () async {
    final SessionState state = await entrar(_ownerUsername, _ownerPassword);

    expect(state.phase, ConnectionPhase.authenticated);
    expect(state.user?.role, Role.owner);
    expect(
      state.permissions.length,
      Permission.values.length,
      reason: 'el Owner debe tener los 25 permisos del catálogo',
    );
  });

  test('un oyente no recibe ni un permiso de administración', () async {
    final SessionState state = await entrar(
      _listenerUsername,
      _listenerPassword,
    );

    expect(state.phase, ConnectionPhase.authenticated);
    expect(state.user?.role, Role.listener);
    expect(state.permissions, hasLength(7));
    for (final Permission prohibido in _soloAdministracion) {
      expect(
        state.permissions.contains(prohibido),
        isFalse,
        reason: 'un oyente no puede tener ${prohibido.wireValue}',
      );
    }
    // Y sí tiene lo suyo: un oyente sin permisos sería otro fallo distinto,
    // y esta prueba pasaría igual sin esta línea.
    expect(state.permissions.contains(Permission.libraryRead), isTrue);
    expect(state.permissions.contains(Permission.playbackUse), isTrue);
  });
}
