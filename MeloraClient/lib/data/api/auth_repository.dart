/// Repositorio del login (`POST /api/v1/auth/login`,
/// `docs/specifications/m3-login.md` §3 y §6.1). Traduce HTTP y
/// `problem+json` a [LoginResult]; no decide ninguna fase de sesión ni
/// ninguna otra regla de negocio (ADR-0016 punto 3), eso es
/// `SessionController`.
library;

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/layout_resolver.dart';
import 'api_client.dart';
import 'login_request.dart';
import 'bootstrap_response.dart';
import 'bootstrap_result.dart';
import 'change_email_result.dart';
import 'change_password_result.dart';
import 'login_response.dart';
import 'login_result.dart';
import 'refresh_request.dart';
import 'reauth_result.dart';
import 'register_result.dart';
import 'refresh_response.dart';
import 'refresh_result.dart';
import 'session_list_response.dart';
import 'session_management_result.dart';

abstract class AuthRepository {
  Future<LoginResult> login({
    required String baseUrl,
    required String username,
    required String password,
    required bool rememberDevice,
    String? deviceName,
    String? platform,

    /// D-96. Opcional: un cliente que no pueda guardarlo sigue entrando.
    String? deviceId,
  });

  /// `POST /api/v1/auth/register` (`docs/specifications/m24a-users.md` §4.3),
  /// público. Éxito con el mismo cuerpo que el login. Nunca lanza.
  Future<RegisterResult> register({
    required String baseUrl,
    required String code,
    required String username,
    required String password,
    required bool rememberDevice,
    String? deviceName,
    String? platform,
    String? deviceId,
  });

  /// `POST /api/v1/auth/refresh` (`docs/specifications/m4-sessions.md`
  /// §7.2), **público**: no lleva `Authorization`. Es la llamada que
  /// `SessionInterceptor` dispara una sola vez bajo varios `401`
  /// concurrentes (R-C1); esta capa solo la traduce, no decide cuándo
  /// llamarla.
  Future<RefreshResult> refresh({
    required String baseUrl,
    required String refreshToken,
  });

  /// `POST /api/v1/auth/logout` (§7.3), autenticado -- `SessionInterceptor`
  /// añade el `Bearer` sobre el `Dio` de sesión. Nunca lanza y nunca
  /// devuelve un resultado que distinga el motivo: la regla es del cliente,
  /// no del servidor -- "un `401` al hacer logout se trata como éxito", y
  /// quien llama siempre completa el cierre de sesión local pase lo que
  /// pase aquí.
  Future<void> logout({required String baseUrl});

  /// `POST /api/v1/auth/logout` con un access token **explícito**, para cerrar
  /// una sesión recién emitida que el cliente descarta (M29 §3.6). Va por el
  /// `Dio` de login, sin `SessionInterceptor`: [logout] adjuntaría el Bearer
  /// de `state.tokens`, que está vacío o es de otra sesión. Nunca lanza.
  Future<void> logoutWithToken({
    required String baseUrl,
    required String accessToken,
  });

  /// `GET /api/v1/me/sessions` (§7.4), autenticado.
  /// Quién eres y qué puedes hacer, en una sola llamada (M5 §4).
  Future<BootstrapResult> bootstrap({required String baseUrl});

  Future<SessionListResult> listSessions({required String baseUrl});

  /// `DELETE /api/v1/me/sessions/{sessionId}` (§7.5), autenticado.
  Future<RevokeSessionResult> revokeSession({
    required String baseUrl,
    required String sessionId,
  });

  /// `POST /api/v1/me/sessions/revoke` (§7.5), autenticado.
  Future<RevokeSessionsResult> revokeSessions({
    required String baseUrl,
    required SessionRevokeScope scope,
  });

  /// `POST /api/v1/me/password` (M24a §1.6), autenticado. Nunca lanza.
  Future<ChangePasswordResult> changePassword({
    required String baseUrl,
    required String currentPassword,
    required String newPassword,
  });

  /// `PATCH /api/v1/me/email` (M24a §2.5), autenticado. [email] `null` quita
  /// el correo. Nunca lanza.
  Future<ChangeEmailResult> changeEmail({
    required String baseUrl,
    required String currentPassword,
    required String? email,
  });

  /// `POST /api/v1/auth/reauth` (M24a-4, D-339), autenticado. La contraseña
  /// va tal cual, sin recortar. Nunca lanza.
  Future<ReauthResult> reauth({
    required String baseUrl,
    required String password,
  });
}

/// Retardo por defecto cuando el servidor manda `429` sin una cabecera
/// `Retry-After` interpretable: mejor una espera corta y segura que tratarlo
/// como un fallo de transporte genérico.
const Duration kDefaultLoginRetryAfter = Duration(seconds: 1);

class DioAuthRepository implements AuthRepository {
  /// [loginDio], si se pasa, es el `Dio` que usa `login` -- **sin**
  /// `SessionInterceptor` en producción (M4 paso 8: el login es público y su
  /// `401 auth.invalid_credentials` no es una sesión muerta; atarlo al mismo
  /// `Dio` que el interceptor vigila le habría hecho tratar esa credencial
  /// incorrecta como el fin de una sesión que nunca llegó a existir). Por
  /// defecto es el mismo [dio] recibido, que es lo que ya usan las pruebas
  /// existentes de este repositorio y del interceptor.
  const DioAuthRepository(Dio dio, {Dio? loginDio})
    : _dio = dio,
      _loginDio = loginDio ?? dio;

  final Dio _dio;
  final Dio _loginDio;

  @override
  Future<LoginResult> login({
    required String baseUrl,
    required String username,
    required String password,
    required bool rememberDevice,
    String? deviceName,
    String? platform,
    String? deviceId,
  }) async {
    try {
      return await _login(
        baseUrl: baseUrl,
        request: LoginRequest(
          username: username,
          password: password,
          rememberDevice: rememberDevice,
          deviceId: deviceId,
          deviceName: deviceName,
          platform: platform,
        ),
      );
    } catch (_) {
      // Catch de último recurso (B1, revisión M2, capa 2, reproducido aquí
      // para el login): un fallo de parseo que escapara a las comprobaciones
      // de tipo de abajo no puede dejar `SessionController.signIn` colgado a
      // medias, ni relanzar y sacar al usuario de la pantalla de login.
      return const LoginServerError();
    }
  }

  Future<LoginResult> _login({
    required String baseUrl,
    required LoginRequest request,
  }) async {
    try {
      final Response<dynamic> response = await _loginDio.post<dynamic>(
        _loginUrl(baseUrl),
        data: request.toJson(),
      );
      final LoginResponse? parsed = _parseSessionResponse(response.data);
      if (parsed == null) {
        return const LoginServerError();
      }
      return LoginSuccess(parsed);
    } on DioException catch (exception) {
      return _translate(exception);
    }
  }

  /// El cuerpo `200` de `/auth/login` y de `/auth/register`, que es el mismo.
  /// `null` si no es un mapa o la forma no encaja con el contrato (§6.1).
  LoginResponse? _parseSessionResponse(dynamic data) {
    final Map<String, dynamic>? body = _asJsonMap(data);
    if (body == null) {
      return null;
    }
    final LoginResponse parsed = LoginResponse.fromJson(body);
    return parsed.isWellFormed ? parsed : null;
  }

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
  }) async {
    try {
      final Response<dynamic> response = await _loginDio.post<dynamic>(
        '${_trim(baseUrl)}/api/v1/auth/register',
        data: <String, dynamic>{
          'code': code,
          'username': username,
          'password': password,
          'remember_device': rememberDevice,
          'device_id': ?deviceId,
          'device_name': ?deviceName,
          'platform': ?platform,
        },
      );
      final LoginResponse? parsed = _parseSessionResponse(response.data);
      return parsed == null ? const RegisterFailure() : RegisterSuccess(parsed);
    } on DioException catch (exception) {
      return _translateRegister(exception);
    } catch (_) {
      return const RegisterFailure();
    }
  }

  RegisterResult _translateRegister(DioException exception) {
    final Response<dynamic>? response = exception.response;
    if (response == null) {
      return const RegisterFailure();
    }
    final Map<String, dynamic>? body = _asJsonMap(response.data);
    return switch (body?['code']) {
      'auth.invitation_invalid' => const RegisterInvitationInvalid(),
      'auth.username_invalid' => const RegisterUsernameInvalid(),
      'auth.username_taken' => const RegisterUsernameTaken(),
      'auth.password_policy' => RegisterPasswordPolicy(
        body?['detail'] is String ? body!['detail'] as String : '',
      ),
      'rate_limited' => RegisterRateLimited(_retryAfter(response)),
      'journal.unavailable' => const RegisterUnavailable(),
      _ => const RegisterFailure(),
    };
  }

  String _loginUrl(String baseUrl) {
    final String trimmed = baseUrl.endsWith('/')
        ? baseUrl.substring(0, baseUrl.length - 1)
        : baseUrl;
    return '$trimmed/api/v1/auth/login';
  }

  @override
  Future<RefreshResult> refresh({
    required String baseUrl,
    required String refreshToken,
  }) async {
    try {
      return await _refresh(
        baseUrl: baseUrl,
        request: RefreshRequest(refreshToken: refreshToken),
      );
    } catch (_) {
      // Mismo catch de último recurso que `login` (B1, revisión M2, capa 2):
      // un fallo de parseo que escapara a las comprobaciones de abajo no
      // puede dejar al interceptor esperando para siempre, ni puede
      // interpretarse como sesión muerta -- eso solo lo dice un `401` de
      // verdad (R-C6).
      return const RefreshUnavailable();
    }
  }

  Future<RefreshResult> _refresh({
    required String baseUrl,
    required RefreshRequest request,
  }) async {
    try {
      final Response<dynamic> response = await _dio.post<dynamic>(
        _refreshUrl(baseUrl),
        data: request.toJson(),
      );
      final Map<String, dynamic>? body = _asJsonMap(response.data);
      if (body == null) {
        return const RefreshUnavailable();
      }
      final RefreshResponse parsed = RefreshResponse.fromJson(body);
      if (!parsed.isWellFormed) {
        return const RefreshUnavailable();
      }
      return RefreshSuccess(parsed);
    } on DioException catch (exception) {
      return _translateRefresh(exception);
    }
  }

  String _refreshUrl(String baseUrl) {
    final String trimmed = baseUrl.endsWith('/')
        ? baseUrl.substring(0, baseUrl.length - 1)
        : baseUrl;
    return '$trimmed/api/v1/auth/refresh';
  }

  /// Solo distingue `401` (sesión muerta, de cualquiera de las tres formas
  /// de §4.4) de todo lo demás (§7.2: `422`, `426`, `429`, `503`, sin
  /// respuesta). No hay más granularidad que traducir: el interceptor trata
  /// los tres códigos de `401` igual, así que esta capa no necesita
  /// leer `code` salvo para `auth.account_disabled`, que tiene texto propio.
  RefreshResult _translateRefresh(DioException exception) {
    final Response<dynamic>? response = exception.response;
    if (response == null) {
      return const RefreshUnavailable();
    }
    if (response.statusCode == 401) {
      final Object? code = _asJsonMap(response.data)?['code'];
      return RefreshSessionEnded(isAccountDisabled: code == accountDisabledCode);
    }
    return const RefreshUnavailable();
  }

  @override
  Future<void> logout({required String baseUrl}) async {
    try {
      await _dio.post<dynamic>(_logoutUrl(baseUrl));
    } catch (_) {
      // §7.3: un `401` (sesión ya muerta) se trata como éxito, y ningún otro
      // fallo -- red, `5xx` -- debe impedir que quien llama complete el
      // cierre de sesión local, que es el objetivo real de esta llamada.
    }
  }

  @override
  Future<void> logoutWithToken({
    required String baseUrl,
    required String accessToken,
  }) async {
    try {
      await _loginDio.post<dynamic>(
        _logoutUrl(baseUrl),
        options: Options(
          headers: <String, dynamic>{'Authorization': 'Bearer $accessToken'},
        ),
      );
    } catch (_) {
      // Igual que [logout]; además el error de Dio puede arrastrar las
      // cabeceras de la petición, así que no se propaga ni se registra.
    }
  }

  String _logoutUrl(String baseUrl) => '${_trim(baseUrl)}/api/v1/auth/logout';

  @override
  Future<BootstrapResult> bootstrap({required String baseUrl}) async {
    try {
      final Response<dynamic> response = await _dio.get<dynamic>(
        '${_trim(baseUrl)}/api/v1/me/bootstrap',
      );
      final Map<String, dynamic>? body = _asJsonMap(response.data);
      if (body == null) {
        return const BootstrapFailure();
      }
      final BootstrapResponse parsed = BootstrapResponse.fromJson(body);
      // Un `200` que no trae identidad no es medio bootstrap: es un servidor
      // que no cumple el contrato, y seguir con él significaría pintar la app
      // con huecos sin saber de quién son.
      return parsed.isWellFormed
          ? BootstrapSuccess(parsed)
          : const BootstrapFailure();
    } catch (_) {
      return const BootstrapFailure();
    }
  }

  @override
  Future<SessionListResult> listSessions({required String baseUrl}) async {
    try {
      final Response<dynamic> response = await _dio.get<dynamic>(
        _sessionsUrl(baseUrl),
      );
      final Map<String, dynamic>? body = _asJsonMap(response.data);
      if (body == null) {
        return const SessionListFailure();
      }
      return SessionListSuccess(SessionListResponse.fromJson(body));
    } catch (_) {
      return const SessionListFailure();
    }
  }

  String _sessionsUrl(String baseUrl) => '${_trim(baseUrl)}/api/v1/me/sessions';

  @override
  Future<RevokeSessionResult> revokeSession({
    required String baseUrl,
    required String sessionId,
  }) async {
    try {
      await _dio.delete<dynamic>('${_sessionsUrl(baseUrl)}/$sessionId');
      return const RevokeSessionSuccess();
    } catch (_) {
      return const RevokeSessionFailure();
    }
  }

  @override
  Future<RevokeSessionsResult> revokeSessions({
    required String baseUrl,
    required SessionRevokeScope scope,
  }) async {
    try {
      final Response<dynamic> response = await _dio.post<dynamic>(
        '${_sessionsUrl(baseUrl)}/revoke',
        data: <String, dynamic>{'scope': scope.wireValue},
      );
      final Map<String, dynamic>? body = _asJsonMap(response.data);
      final Object? count = body?['revoked_count'];
      return RevokeSessionsSuccess(count is int ? count : 0);
    } catch (_) {
      return const RevokeSessionsFailure();
    }
  }

  @override
  Future<ChangePasswordResult> changePassword({
    required String baseUrl,
    required String currentPassword,
    required String newPassword,
  }) async {
    try {
      await _dio.post<dynamic>(
        '${_trim(baseUrl)}/api/v1/me/password',
        data: <String, dynamic>{
          'current_password': currentPassword,
          'new_password': newPassword,
        },
      );
      return const ChangePasswordSuccess();
    } on DioException catch (exception) {
      return _translateChangePassword(exception);
    } catch (_) {
      return const ChangePasswordFailure();
    }
  }

  ChangePasswordResult _translateChangePassword(DioException exception) {
    final Map<String, dynamic>? body = _asJsonMap(exception.response?.data);
    switch (body?['code']) {
      case 'auth.password_policy':
        final Object? detail = body?['detail'];
        return ChangePasswordPolicyViolation(detail is String ? detail : '');
      case 'auth.invalid_current_password':
        return const ChangePasswordWrongCurrent();
      case 'rate_limited':
        return const ChangePasswordRateLimited();
      default:
        return const ChangePasswordFailure();
    }
  }

  @override
  Future<ChangeEmailResult> changeEmail({
    required String baseUrl,
    required String currentPassword,
    required String? email,
  }) async {
    try {
      await _dio.patch<dynamic>(
        '${_trim(baseUrl)}/api/v1/me/email',
        data: <String, dynamic>{
          'current_password': currentPassword,
          'email': email,
        },
      );
      return const ChangeEmailSuccess();
    } on DioException catch (exception) {
      final Map<String, dynamic>? body = _asJsonMap(exception.response?.data);
      return switch (body?['code']) {
        'users.email_invalid' => const ChangeEmailInvalid(),
        'auth.invalid_current_password' => const ChangeEmailWrongPassword(),
        'users.email_taken' => const ChangeEmailTaken(),
        'rate_limited' => const ChangeEmailRateLimited(),
        'unavailable' => const ChangeEmailUnavailable(),
        _ => const ChangeEmailFailure(),
      };
    } catch (_) {
      return const ChangeEmailFailure();
    }
  }

  @override
  Future<ReauthResult> reauth({
    required String baseUrl,
    required String password,
  }) async {
    try {
      await _dio.post<dynamic>(
        '${_trim(baseUrl)}/api/v1/auth/reauth',
        data: <String, dynamic>{'password': password},
      );
      return const ReauthSuccess();
    } on DioException catch (exception) {
      final Response<dynamic>? response = exception.response;
      final Map<String, dynamic>? body = _asJsonMap(response?.data);
      return switch (body?['code']) {
        'auth.invalid_current_password' => const ReauthWrongPassword(),
        'rate_limited' => ReauthRateLimited(_retryAfter(response!)),
        'unavailable' => const ReauthUnavailable(),
        _ => const ReauthFailure(),
      };
    } catch (_) {
      return const ReauthFailure();
    }
  }

  String _trim(String baseUrl) =>
      baseUrl.endsWith('/') ? baseUrl.substring(0, baseUrl.length - 1) : baseUrl;

  LoginResult _translate(DioException exception) {
    final Response<dynamic>? response = exception.response;
    if (response == null) {
      // Sin respuesta: no resuelve, no conecta, TLS inválido, tiempo de
      // espera agotado.
      return const LoginUnreachable();
    }

    final Map<String, dynamic>? body = _asJsonMap(response.data);
    final Object? code = body?['code'];
    if (body == null || code is! String) {
      // Respuesta de error sin `problem+json` interpretable: fallo de
      // servidor genérico, nunca un éxito silencioso (ADR-0016 punto 4).
      return const LoginServerError();
    }

    switch (code) {
      case 'auth.invalid_credentials':
        return const LoginInvalidCredentials();
      case 'rate_limited':
        return LoginRateLimited(_retryAfter(response));
      case 'client.too_old':
        final Object? minimumVersion = body['minimum_client_version'];
        return LoginClientTooOld(
          minimumVersion is String ? minimumVersion : '',
        );
      default:
        // `validation_error` (422), `unavailable` (503) o cualquier código
        // que este cliente no reconozca todavía: fallo de servidor genérico,
        // nunca un cubo inventado (ADR-0011 §5, evolución aditiva).
        return const LoginServerError();
    }
  }

  /// `Retry-After` en segundos, tal y como lo manda el servidor
  /// (`docs/specifications/m3-login.md` §3.3). Un valor ausente o
  /// ilegible no puede tirar la traducción entera: cae a
  /// [kDefaultLoginRetryAfter].
  Duration _retryAfter(Response<dynamic> response) {
    final String? header = response.headers.value('retry-after');
    final int? seconds = header == null ? null : int.tryParse(header.trim());
    if (seconds == null || seconds < 0) {
      return kDefaultLoginRetryAfter;
    }
    return Duration(seconds: seconds);
  }

  /// `dio` ya decodifica JSON a `Map` en el caso normal; esto solo cubre el
  /// caso defensivo de un servidor que responda un cuerpo JSON como texto
  /// plano, o algo que no sea JSON en absoluto.
  Map<String, dynamic>? _asJsonMap(dynamic data) {
    if (data is Map<String, dynamic>) {
      return data;
    }
    return null;
  }
}

/// `Dio` de las peticiones de sesión: refresh, logout y `/me/sessions`. M4
/// paso 8 le instala `SessionInterceptor` desde
/// `state/session_controller.dart` (`SessionController` es quien implementa
/// `SessionAuthenticator`; esa dirección -- `state/` conoce `data/api/`,
/// nunca al revés -- es la que ya exige ADR-0016 punto 3). Expuesto aparte
/// de [authRepositoryProvider] para que quien instale el interceptor no
/// tenga que reconstruir el `Dio` que el repositorio ya usa.
final Provider<Dio> sessionDioProvider = Provider<Dio>((Ref ref) {
  return createMeloraDio(platformName: LayoutResolver.platformName());
});

/// `Dio` exclusivo de `POST /auth/login` (M4 paso 8): **nunca** lleva
/// `SessionInterceptor`. El login es público y su `401
/// auth.invalid_credentials` no es un `auth.token_expired`; conectarlo al
/// mismo `Dio` que el interceptor vigila le haría llamar a
/// `onSessionEnded()` sobre un usuario que solo escribió mal la contraseña
/// -- exactamente lo que M4 paso 7 dejó pendiente de resolver a propósito.
final Provider<Dio> loginDioProvider = Provider<Dio>((Ref ref) {
  return createMeloraDio(platformName: LayoutResolver.platformName());
});

/// `Dio` se construye una vez, con la plataforma real resuelta por
/// [LayoutResolver] (único sitio que consulta la plataforma real), igual que
/// `handshakeRepositoryProvider`.
final Provider<AuthRepository> authRepositoryProvider =
    Provider<AuthRepository>((Ref ref) {
      return DioAuthRepository(
        ref.watch(sessionDioProvider),
        loginDio: ref.watch(loginDioProvider),
      );
    });
