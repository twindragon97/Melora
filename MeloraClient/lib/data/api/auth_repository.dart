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
import 'login_response.dart';
import 'login_result.dart';

abstract class AuthRepository {
  Future<LoginResult> login({
    required String baseUrl,
    required String username,
    required String password,
    required bool rememberDevice,
    String? deviceName,
    String? platform,
  });
}

/// Retardo por defecto cuando el servidor manda `429` sin una cabecera
/// `Retry-After` interpretable: mejor una espera corta y segura que tratarlo
/// como un fallo de transporte genérico.
const Duration kDefaultLoginRetryAfter = Duration(seconds: 1);

class DioAuthRepository implements AuthRepository {
  const DioAuthRepository(this._dio);

  final Dio _dio;

  @override
  Future<LoginResult> login({
    required String baseUrl,
    required String username,
    required String password,
    required bool rememberDevice,
    String? deviceName,
    String? platform,
  }) async {
    try {
      return await _login(
        baseUrl: baseUrl,
        request: LoginRequest(
          username: username,
          password: password,
          rememberDevice: rememberDevice,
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
      final Response<dynamic> response = await _dio.post<dynamic>(
        _loginUrl(baseUrl),
        data: request.toJson(),
      );
      final Map<String, dynamic>? body = _asJsonMap(response.data);
      if (body == null) {
        return const LoginServerError();
      }
      final LoginResponse parsed = LoginResponse.fromJson(body);
      if (!parsed.isWellFormed) {
        // `200`, pero la forma no encaja con el contrato (§6.1).
        return const LoginServerError();
      }
      return LoginSuccess(parsed);
    } on DioException catch (exception) {
      return _translate(exception);
    }
  }

  String _loginUrl(String baseUrl) {
    final String trimmed = baseUrl.endsWith('/')
        ? baseUrl.substring(0, baseUrl.length - 1)
        : baseUrl;
    return '$trimmed/api/v1/auth/login';
  }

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

/// `Dio` se construye una vez, con la plataforma real resuelta por
/// [LayoutResolver] (único sitio que consulta la plataforma real), igual que
/// `handshakeRepositoryProvider`.
final Provider<AuthRepository> authRepositoryProvider =
    Provider<AuthRepository>((Ref ref) {
      return DioAuthRepository(
        createMeloraDio(platformName: LayoutResolver.platformName()),
      );
    });
