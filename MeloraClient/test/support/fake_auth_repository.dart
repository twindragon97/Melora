// Doble de transporte para pruebas de `SessionController` y de cualquier
// pantalla que necesite sesión iniciada (M3): implementa `AuthRepository`
// sin tocar la red, así que estas pruebas nunca dependen de que haya un
// servidor levantado.

import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/data/api/bootstrap_response.dart';
import 'package:melora_client/data/api/bootstrap_result.dart';
import 'package:melora_client/data/api/change_email_result.dart';
import 'package:melora_client/data/api/change_password_result.dart';
import 'package:melora_client/data/api/login_response.dart';
import 'package:melora_client/data/api/login_result.dart';
import 'package:melora_client/data/api/reauth_result.dart';
import 'package:melora_client/data/api/refresh_result.dart';
import 'package:melora_client/data/api/register_result.dart';
import 'package:melora_client/data/api/session_list_response.dart';
import 'package:melora_client/data/api/session_management_result.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/mock/mock_permissions.dart';

typedef LoginHandler =
    Future<LoginResult> Function({
      required String baseUrl,
      required String username,
      required String password,
      required bool rememberDevice,
      String? deviceName,
      String? platform,
      String? deviceId,
    });

typedef RegisterHandler = Future<RegisterResult> Function();

typedef RefreshHandler =
    Future<RefreshResult> Function({
      required String baseUrl,
      required String refreshToken,
    });

typedef LogoutHandler = Future<void> Function({required String baseUrl});

typedef LogoutWithTokenHandler =
    Future<void> Function({
      required String baseUrl,
      required String accessToken,
    });

typedef ListSessionsHandler =
    Future<SessionListResult> Function({required String baseUrl});

typedef BootstrapHandler =
    Future<BootstrapResult> Function({required String baseUrl});

typedef RevokeSessionHandler =
    Future<RevokeSessionResult> Function({
      required String baseUrl,
      required String sessionId,
    });

typedef RevokeSessionsHandler =
    Future<RevokeSessionsResult> Function({
      required String baseUrl,
      required SessionRevokeScope scope,
    });

/// Ninguna prueba que exista antes de M4 refresca nada: este doble por
/// defecto falla con un mensaje claro si alguna acaba llamando a `refresh`
/// sin que quien construyó el doble lo haya previsto, en vez de devolver un
/// resultado silencioso que ocultaría el olvido.
Future<RefreshResult> _unexpectedRefresh({
  required String baseUrl,
  required String refreshToken,
}) {
  throw UnimplementedError(
    'FakeAuthRepository.refresh() no tiene handler: pásale uno si la '
    'prueba necesita refrescar.',
  );
}

Future<void> _noopLogout({required String baseUrl}) async {}

Future<void> _noopLogoutWithToken({
  required String baseUrl,
  required String accessToken,
}) async {}

Future<SessionListResult> _emptySessionList({required String baseUrl}) async {
  return const SessionListSuccess(
    SessionListResponse(items: <SessionListItemResponse>[]),
  );
}

/// Bootstrap por defecto: el Owner con **los 25 permisos del catálogo
/// real**. Antes de M5 las pruebas heredaban los permisos del usuario de
/// demostración; ahora vienen de donde vienen en producción, que es una
/// respuesta del servidor.
Future<BootstrapResult> _ownerBootstrap({required String baseUrl}) async =>
    BootstrapSuccess(buildBootstrapResponse());

Future<RevokeSessionResult> _succeedingRevokeSession({
  required String baseUrl,
  required String sessionId,
}) async => const RevokeSessionSuccess();

Future<RevokeSessionsResult> _succeedingRevokeSessions({
  required String baseUrl,
  required SessionRevokeScope scope,
}) async => const RevokeSessionsSuccess(0);

class FakeAuthRepository implements AuthRepository {
  FakeAuthRepository(
    this._loginHandler, {
    RefreshHandler? refreshHandler,
    LogoutHandler? logoutHandler,
    LogoutWithTokenHandler? logoutWithTokenHandler,
    BootstrapHandler? bootstrapHandler,
    ListSessionsHandler? listSessionsHandler,
    RevokeSessionHandler? revokeSessionHandler,
    RevokeSessionsHandler? revokeSessionsHandler,
  }) : _refreshHandler = refreshHandler ?? _unexpectedRefresh,
       _logoutHandler = logoutHandler ?? _noopLogout,
       _logoutWithTokenHandler = logoutWithTokenHandler ?? _noopLogoutWithToken,
       _bootstrapHandler = bootstrapHandler ?? _ownerBootstrap,
       _listSessionsHandler = listSessionsHandler ?? _emptySessionList,
       _revokeSessionHandler = revokeSessionHandler ?? _succeedingRevokeSession,
       _revokeSessionsHandler =
           revokeSessionsHandler ?? _succeedingRevokeSessions;

  final LoginHandler _loginHandler;
  final RefreshHandler _refreshHandler;
  final LogoutHandler _logoutHandler;
  final LogoutWithTokenHandler _logoutWithTokenHandler;
  final BootstrapHandler _bootstrapHandler;
  final ListSessionsHandler _listSessionsHandler;
  final RevokeSessionHandler _revokeSessionHandler;
  final RevokeSessionsHandler _revokeSessionsHandler;

  @override
  Future<LoginResult> login({
    required String baseUrl,
    required String username,
    required String password,
    required bool rememberDevice,
    String? deviceName,
    String? platform,
    String? deviceId,
  }) => _loginHandler(
    baseUrl: baseUrl,
    username: username,
    password: password,
    rememberDevice: rememberDevice,
    deviceName: deviceName,
    platform: platform,
    deviceId: deviceId,
  );

  /// Cuerpos de `register` recibidos, para las pruebas del registro (M24a-3
  /// C4). Sin handler, registrar falla de forma visible.
  final List<Map<String, Object?>> registerCalls = <Map<String, Object?>>[];
  RegisterHandler? registerHandler;

  @override
  Future<RegisterResult> register({
    required String baseUrl,
    required String code,
    required String username,
    required String password,
    required bool rememberDevice,
    String? deviceName,
    String? platform,
    String? deviceId,
  }) {
    registerCalls.add(<String, Object?>{
      'base_url': baseUrl,
      'code': code,
      'username': username,
      'password': password,
      'remember_device': rememberDevice,
      'device_name': deviceName,
      'platform': platform,
      'device_id': deviceId,
    });
    final RegisterHandler? handler = registerHandler;
    if (handler == null) {
      throw UnimplementedError('FakeAuthRepository.registerHandler sin fijar.');
    }
    return handler();
  }

  @override
  Future<RefreshResult> refresh({
    required String baseUrl,
    required String refreshToken,
  }) => _refreshHandler(baseUrl: baseUrl, refreshToken: refreshToken);

  @override
  Future<void> logout({required String baseUrl}) =>
      _logoutHandler(baseUrl: baseUrl);

  @override
  Future<void> logoutWithToken({
    required String baseUrl,
    required String accessToken,
  }) => _logoutWithTokenHandler(baseUrl: baseUrl, accessToken: accessToken);

  @override
  Future<BootstrapResult> bootstrap({required String baseUrl}) =>
      _bootstrapHandler(baseUrl: baseUrl);

  @override
  Future<SessionListResult> listSessions({required String baseUrl}) =>
      _listSessionsHandler(baseUrl: baseUrl);

  @override
  Future<RevokeSessionResult> revokeSession({
    required String baseUrl,
    required String sessionId,
  }) => _revokeSessionHandler(baseUrl: baseUrl, sessionId: sessionId);

  @override
  Future<RevokeSessionsResult> revokeSessions({
    required String baseUrl,
    required SessionRevokeScope scope,
  }) => _revokeSessionsHandler(baseUrl: baseUrl, scope: scope);

  @override
  Future<ChangePasswordResult> changePassword({
    required String baseUrl,
    required String currentPassword,
    required String newPassword,
  }) async => const ChangePasswordSuccess();

  @override
  Future<ChangeEmailResult> changeEmail({
    required String baseUrl,
    required String currentPassword,
    required String? email,
  }) async => const ChangeEmailSuccess();

  @override
  Future<ReauthResult> reauth({
    required String baseUrl,
    required String password,
  }) async => const ReauthSuccess();
}

/// Cuerpo `200` válido por defecto (`docs/specifications/m3-login.md` §3.2),
/// con la identidad de `mock_users.joel`: las pruebas que no ejercitan el
/// mapeo del login en sí (navegación, descargas, sesiones activas...) solo
/// necesitan llegar a `authenticated` de forma fiable y reconocible.
LoginResponse buildLoginResponse({
  String accessToken = 'test-access-token',
  String tokenType = 'Bearer',
  int expiresInSeconds = 900,
  String sessionId = 'session-test',
  String userId = 'user-joel',
  String username = 'joel',
  String displayName = 'Joel',
  String refreshToken = 'test-refresh-token',
  int refreshExpiresInSeconds = 7776000,
}) {
  return LoginResponse(
    accessToken: accessToken,
    tokenType: tokenType,
    expiresInSeconds: expiresInSeconds,
    sessionId: sessionId,
    user: LoginUserResponse(
      id: userId,
      username: username,
      displayName: displayName,
    ),
    refreshToken: refreshToken,
    refreshExpiresInSeconds: refreshExpiresInSeconds,
  );
}

/// `LoginHandler` que ignora lo que se le manda y siempre devuelve
/// [result]: azúcar para las pruebas de `SessionController.signIn` que
/// ejercitan un único resultado de dominio (`docs/specifications/
/// m3-login.md` §6.1) sin repetir la firma completa del `typedef` en cada
/// caso.
LoginHandler alwaysReturning(LoginResult result) {
  return ({
    required String baseUrl,
    required String username,
    required String password,
    required bool rememberDevice,
    String? deviceName,
    String? platform,
    String? deviceId,
  }) async => result;
}

/// `AuthRepository` que siempre autentica con éxito, devolviendo la
/// identidad de `mock_users.joel`. Para las pruebas que solo necesitan una
/// sesión iniciada, no el mapeo de resultados del login: se usa como
/// `authRepositoryProvider.overrideWithValue(alwaysSucceedingAuthRepository())`.
AuthRepository alwaysSucceedingAuthRepository({Role role = Role.owner}) {
  return FakeAuthRepository(
    alwaysReturning(LoginSuccess(buildLoginResponse())),
    bootstrapHandler: ({required String baseUrl}) async =>
        BootstrapSuccess(buildBootstrapResponse(role: role)),
  );
}

/// Respuesta de `/me/bootstrap` para pruebas.
///
/// Por defecto, el Owner con el catálogo entero. `permissions` se pasa
/// explícito cuando la prueba quiere comprobar que **con menos permisos se
/// ve menos**, que es la mitad de M5 que importa.
BootstrapResponse buildBootstrapResponse({
  String userId = 'user-joel',
  String username = 'joel',
  String displayName = 'Joel',
  String email = 'joel@melora.io',
  Role role = Role.owner,
  Set<Permission>? permissions,
  DateTime? createdAt,
  int permissionsVersion = 1,
  Set<String> serverFeatures = const <String>{},
}) {
  return BootstrapResponse(
    user: BootstrapUserResponse(
      id: userId,
      username: username,
      displayName: displayName,
      email: email,
      role: role,
      createdAt: createdAt ?? DateTime.utc(2026, 1, 1),
    ),
    permissions: permissions ?? mockRolePermissions[role]!,
    permissionsVersion: permissionsVersion,
    serverFeatures: serverFeatures,
  );
}
