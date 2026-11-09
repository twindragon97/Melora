/// Administración de cuentas: `GET /api/v1/admin/users` (requiere
/// `users.read`) y la foto ajena `GET /api/v1/users/{id}/avatar`, M24a-2 C1.
///
/// Vive en `data/api/` porque es el único sitio que puede usar `dio`
/// (ADR-0016). Traduce HTTP a resultados cerrados y nunca lanza, salvo
/// [AdminUsersRepository.fetchAvatar], que deja pasar lo que no sea 404 para
/// que no se cachee como «sin foto».
library;

import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../domain/user.dart';
import 'auth_repository.dart' show sessionDioProvider;

/// Una cuenta tal como la lista el servidor.
class AdminUserSummary {
  const AdminUserSummary({
    required this.userId,
    required this.username,
    required this.displayName,
    required this.role,
    required this.isDisabled,
    required this.lastSeenAt,
    required this.avatarVersion,
    required this.isSelf,
  });

  /// Lanza si falta un campo obligatorio; el repositorio lo traduce a fallo.
  factory AdminUserSummary.fromJson(Map<String, dynamic> json) {
    final String? lastSeen = json['last_seen_at'] as String?;
    return AdminUserSummary(
      userId: json['user_id'] as String,
      username: json['username'] as String,
      displayName: json['display_name'] as String,
      role: switch (json['role']) {
        'owner' => Role.owner,
        'admin' => Role.admin,
        _ => Role.listener,
      },
      isDisabled: json['status'] == 'disabled',
      lastSeenAt: lastSeen == null ? null : DateTime.parse(lastSeen),
      avatarVersion: json['avatar_version'] as String?,
      isSelf: json['is_self'] as bool? ?? false,
    );
  }

  final String userId;
  final String username;
  final String displayName;
  final Role role;
  final bool isDisabled;
  final DateTime? lastSeenAt;
  final String? avatarVersion;
  final bool isSelf;
}

sealed class AdminUsersResult {
  const AdminUsersResult();
}

/// `200`, ya en el orden del servidor.
class AdminUsersLoaded extends AdminUsersResult {
  const AdminUsersLoaded(this.users);
  final List<AdminUserSummary> users;
}

/// `403`: la sesión ya no tiene `users.read`.
class AdminUsersForbidden extends AdminUsersResult {
  const AdminUsersForbidden();
}

/// `503 unavailable`.
class AdminUsersUnavailable extends AdminUsersResult {
  const AdminUsersUnavailable();
}

/// Sin respuesta, cuerpo ilegible o un código que este cliente no conoce.
class AdminUsersFailure extends AdminUsersResult {
  const AdminUsersFailure();
}

/// Una acción tal como la permite el servidor: [reason] es el código que
/// explica por qué no (`users.target_is_peer_admin`...), `null` si [allowed].
class AdminAction {
  const AdminAction({required this.allowed, this.reason});

  factory AdminAction.fromJson(Map<String, dynamic> json) => AdminAction(
    allowed: json['allowed'] as bool,
    reason: json['reason'] as String?,
  );

  final bool allowed;
  final String? reason;
}

/// `GET /admin/users/{id}`: la cuenta más lo que se puede hacer con ella.
class AdminUserDetail {
  const AdminUserDetail({
    required this.summary,
    required this.createdAt,
    required this.email,
    required this.revokedPermissions,
    required this.revocablePermissions,
    required this.actions,
  });

  /// Lanza si falta un campo obligatorio; el repositorio lo traduce a fallo.
  factory AdminUserDetail.fromJson(Map<String, dynamic> json) {
    final Map<String, dynamic> actions =
        json['actions'] as Map<String, dynamic>;
    return AdminUserDetail(
      summary: AdminUserSummary.fromJson(json),
      createdAt: DateTime.parse(json['created_at'] as String),
      email: json['email'] as String?,
      revokedPermissions: List<String>.from(
        json['revoked_permissions'] as List,
      ),
      revocablePermissions: List<String>.from(
        json['revocable_permissions'] as List,
      ),
      actions: <String, AdminAction>{
        for (final MapEntry<String, dynamic> entry in actions.entries)
          entry.key: AdminAction.fromJson(entry.value as Map<String, dynamic>),
      },
    );
  }

  final AdminUserSummary summary;
  final DateTime createdAt;
  final String? email;
  final List<String> revokedPermissions;
  final List<String> revocablePermissions;

  /// Por nombre del servidor: `disable`, `enable`, `change_role`,
  /// `edit_permissions`, `reset_password`, `delete`, `make_owner`.
  final Map<String, AdminAction> actions;

  /// Una acción que el servidor no mandó se trata como no permitida.
  AdminAction action(String name) =>
      actions[name] ??
      const AdminAction(allowed: false, reason: 'users.not_available_yet');
}

sealed class AdminUserDetailResult {
  const AdminUserDetailResult();
}

class AdminUserDetailLoaded extends AdminUserDetailResult {
  const AdminUserDetailLoaded(this.detail);
  final AdminUserDetail detail;
}

/// `404 users.not_found`.
class AdminUserDetailNotFound extends AdminUserDetailResult {
  const AdminUserDetailNotFound();
}

/// `403`.
class AdminUserDetailForbidden extends AdminUserDetailResult {
  const AdminUserDetailForbidden();
}

/// `503`.
class AdminUserDetailUnavailable extends AdminUserDetailResult {
  const AdminUserDetailUnavailable();
}

class AdminUserDetailFailure extends AdminUserDetailResult {
  const AdminUserDetailFailure();
}

sealed class AdminActionResult {
  const AdminActionResult();
}

/// `204`.
class AdminActionDone extends AdminActionResult {
  const AdminActionDone();
}

/// El servidor contestó con un error: [status] y el `code` del problem+json
/// (`null` si no vino). `409` significa que el estado cambió por otro lado.
class AdminActionRejected extends AdminActionResult {
  const AdminActionRejected({required this.status, this.code});
  final int status;
  final String? code;
}

/// Sin respuesta o cuerpo ilegible.
class AdminActionFailure extends AdminActionResult {
  const AdminActionFailure();
}

/// Respuesta `201` de `POST /admin/users/{id}/credential-reset`. [link] y
/// [code] son el secreto: el servidor solo los da aquí.
class IssuedCredentialReset {
  const IssuedCredentialReset({
    required this.link,
    required this.code,
    required this.expiresAt,
    required this.linkUsesPublicUrl,
  });

  /// Lanza si falta un campo obligatorio; el repositorio lo traduce a fallo.
  factory IssuedCredentialReset.fromJson(Map<String, dynamic> json) {
    return IssuedCredentialReset(
      link: json['link'] as String,
      code: json['code'] as String,
      expiresAt: DateTime.parse(json['expires_at'] as String),
      linkUsesPublicUrl: json['link_uses_public_url'] as bool,
    );
  }

  final String link;
  final String code;
  final DateTime expiresAt;
  final bool linkUsesPublicUrl;

  @override
  String toString() => 'IssuedCredentialReset()';
}

sealed class CredentialResetResult {
  const CredentialResetResult();
}

class CredentialResetIssued extends CredentialResetResult {
  const CredentialResetIssued(this.reset);
  final IssuedCredentialReset reset;
}

/// `403 auth.reauth_required`: la sesión debe confirmar la contraseña.
class CredentialResetReauthRequired extends CredentialResetResult {
  const CredentialResetReauthRequired();
}

/// Rechazo con motivo: [code] es el `code` del problem+json (`null` si no
/// vino). `409 users.target_disabled` también llega aquí.
class CredentialResetDenied extends CredentialResetResult {
  const CredentialResetDenied({required this.status, this.code});
  final int status;
  final String? code;
}

/// Sin respuesta, `503` o cuerpo ilegible.
class CredentialResetFailure extends CredentialResetResult {
  const CredentialResetFailure();
}

/// Resultado de `DELETE /admin/users/{id}` (M24a-5).
sealed class DeleteUserResult {
  const DeleteUserResult();
}

/// `204`.
class DeleteUserDone extends DeleteUserResult {
  const DeleteUserDone();
}

/// `403 auth.reauth_required`: la sesión debe confirmar la contraseña.
class DeleteUserReauthRequired extends DeleteUserResult {
  const DeleteUserReauthRequired();
}

/// `403` con otro motivo: [code] es el `code` del problem+json
/// (`auth.permission_denied`, un motivo de `can_act_on`...), `null` si no vino.
class DeleteUserDenied extends DeleteUserResult {
  const DeleteUserDenied({this.code});
  final String? code;
}

/// `404 users.not_found`.
class DeleteUserNotFound extends DeleteUserResult {
  const DeleteUserNotFound();
}

/// `409 users.last_owner`.
class DeleteUserLastOwner extends DeleteUserResult {
  const DeleteUserLastOwner();
}

/// `503` (`journal.unavailable` o `unavailable`).
class DeleteUserUnavailable extends DeleteUserResult {
  const DeleteUserUnavailable();
}

/// Sin respuesta o un código que este cliente no conoce.
class DeleteUserFailure extends DeleteUserResult {
  const DeleteUserFailure();
}

/// Resultado de `POST /admin/users/{id}/owner-transfer` (M24a-6). La
/// contraseña del cuerpo ya es la reautenticación: no hay variante de reauth.
sealed class TransferOwnershipResult {
  const TransferOwnershipResult();
}

/// `204`.
class TransferOwnershipDone extends TransferOwnershipResult {
  const TransferOwnershipDone();
}

/// `403 auth.invalid_current_password`. La sesión sigue abierta.
class TransferOwnershipWrongPassword extends TransferOwnershipResult {
  const TransferOwnershipWrongPassword();
}

/// `403` con otro motivo (`auth.permission_denied`...).
class TransferOwnershipDenied extends TransferOwnershipResult {
  const TransferOwnershipDenied({this.code});
  final String? code;
}

/// `404 users.not_found`.
class TransferOwnershipNotFound extends TransferOwnershipResult {
  const TransferOwnershipNotFound();
}

/// `409`: [code] es `users.target_not_active_admin` o `users.target_is_self`.
class TransferOwnershipConflict extends TransferOwnershipResult {
  const TransferOwnershipConflict({this.code});
  final String? code;
}

/// `503` (`journal.unavailable` o `unavailable`).
class TransferOwnershipUnavailable extends TransferOwnershipResult {
  const TransferOwnershipUnavailable();
}

/// `429 rate_limited`; la hoja no cuenta la espera, sólo pide aguardar.
class TransferOwnershipRateLimited extends TransferOwnershipResult {
  const TransferOwnershipRateLimited();
}

/// Sin respuesta o un código que este cliente no conoce.
class TransferOwnershipFailure extends TransferOwnershipResult {
  const TransferOwnershipFailure();
}

class AdminUsersRepository {
  const AdminUsersRepository(this._dio);

  final Dio _dio;

  /// La contraseña va tal cual: recortarla la cambiaría.
  Future<TransferOwnershipResult> transferOwnership({
    required String baseUrl,
    required String userId,
    required String currentPassword,
  }) async {
    try {
      await _dio.post<dynamic>(
        '${_trim(baseUrl)}/api/v1/admin/users/'
        '${Uri.encodeComponent(userId)}/owner-transfer',
        data: <String, String>{'current_password': currentPassword},
      );
      return const TransferOwnershipDone();
    } on DioException catch (exception) {
      final int? status = exception.response?.statusCode;
      final String? code = _codeOf(exception.response?.data);
      return switch (status) {
        403 when code == 'auth.invalid_current_password' =>
          const TransferOwnershipWrongPassword(),
        403 => TransferOwnershipDenied(code: code),
        404 => const TransferOwnershipNotFound(),
        409 => TransferOwnershipConflict(code: code),
        429 => const TransferOwnershipRateLimited(),
        503 => const TransferOwnershipUnavailable(),
        _ => const TransferOwnershipFailure(),
      };
    } catch (_) {
      return const TransferOwnershipFailure();
    }
  }

  Future<DeleteUserResult> deleteUser({
    required String baseUrl,
    required String userId,
  }) async {
    try {
      await _dio.delete<dynamic>(
        '${_trim(baseUrl)}/api/v1/admin/users/${Uri.encodeComponent(userId)}',
      );
      return const DeleteUserDone();
    } on DioException catch (exception) {
      final int? status = exception.response?.statusCode;
      final String? code = _codeOf(exception.response?.data);
      return switch (status) {
        403 when code == 'auth.reauth_required' =>
          const DeleteUserReauthRequired(),
        403 => DeleteUserDenied(code: code),
        404 => const DeleteUserNotFound(),
        409 when code == 'users.last_owner' => const DeleteUserLastOwner(),
        503 => const DeleteUserUnavailable(),
        _ => const DeleteUserFailure(),
      };
    } catch (_) {
      return const DeleteUserFailure();
    }
  }

  /// [clientBaseUrl] es la dirección del servidor tal como la guardó la app.
  Future<CredentialResetResult> issueCredentialReset({
    required String baseUrl,
    required String userId,
    required String clientBaseUrl,
  }) async {
    try {
      final Response<dynamic> response = await _dio.post<dynamic>(
        '${_trim(baseUrl)}/api/v1/admin/users/'
        '${Uri.encodeComponent(userId)}/credential-reset',
        data: <String, Object>{'client_base_url': _trim(clientBaseUrl)},
      );
      return CredentialResetIssued(
        IssuedCredentialReset.fromJson(response.data as Map<String, dynamic>),
      );
    } on DioException catch (exception) {
      final int? status = exception.response?.statusCode;
      final String? code = _codeOf(exception.response?.data);
      if (status == 403 && code == 'auth.reauth_required') {
        return const CredentialResetReauthRequired();
      }
      if (status == null || status >= 500) {
        return const CredentialResetFailure();
      }
      return CredentialResetDenied(status: status, code: code);
    } catch (_) {
      return const CredentialResetFailure();
    }
  }

  Future<AdminUserDetailResult> fetchUser({
    required String baseUrl,
    required String userId,
  }) async {
    try {
      final Response<dynamic> response = await _dio.get<dynamic>(
        '${_trim(baseUrl)}/api/v1/admin/users/${Uri.encodeComponent(userId)}',
      );
      final Object? body = response.data;
      if (body is! Map<String, dynamic>) {
        return const AdminUserDetailFailure();
      }
      return AdminUserDetailLoaded(AdminUserDetail.fromJson(body));
    } on DioException catch (exception) {
      return switch (exception.response?.statusCode) {
        404 => const AdminUserDetailNotFound(),
        403 => const AdminUserDetailForbidden(),
        503 => const AdminUserDetailUnavailable(),
        _ => const AdminUserDetailFailure(),
      };
    } catch (_) {
      return const AdminUserDetailFailure();
    }
  }

  Future<AdminActionResult> disable({
    required String baseUrl,
    required String userId,
  }) => _send('POST', baseUrl, '${Uri.encodeComponent(userId)}/disable');

  Future<AdminActionResult> enable({
    required String baseUrl,
    required String userId,
  }) => _send('POST', baseUrl, '${Uri.encodeComponent(userId)}/enable');

  Future<AdminActionResult> changeRole({
    required String baseUrl,
    required String userId,
    required Role role,
  }) => _send(
    'PUT',
    baseUrl,
    '${Uri.encodeComponent(userId)}/role',
    <String, Object>{'role': role == Role.admin ? 'admin' : 'listener'},
  );

  /// [revoked] es el conjunto completo deseado, no un delta.
  Future<AdminActionResult> setRevokedPermissions({
    required String baseUrl,
    required String userId,
    required List<String> revoked,
  }) => _send(
    'PUT',
    baseUrl,
    '${Uri.encodeComponent(userId)}/permissions',
    <String, Object>{'revoked': revoked},
  );

  Future<AdminActionResult> _send(
    String method,
    String baseUrl,
    String path, [
    Object? body,
  ]) async {
    try {
      await _dio.request<dynamic>(
        '${_trim(baseUrl)}/api/v1/admin/users/$path',
        data: body,
        options: Options(method: method),
      );
      return const AdminActionDone();
    } on DioException catch (exception) {
      final int? status = exception.response?.statusCode;
      if (status == null) {
        return const AdminActionFailure();
      }
      return AdminActionRejected(
        status: status,
        code: _codeOf(exception.response?.data),
      );
    } catch (_) {
      return const AdminActionFailure();
    }
  }

  static String? _codeOf(Object? data) {
    Object? decoded = data;
    if (data is String && data.isNotEmpty) {
      try {
        decoded = jsonDecode(data);
      } on FormatException {
        return null;
      }
    }
    final Object? code = decoded is Map ? decoded['code'] : null;
    return code is String ? code : null;
  }

  Future<AdminUsersResult> fetchUsers({required String baseUrl}) async {
    try {
      final Response<dynamic> response = await _dio.get<dynamic>(
        '${_trim(baseUrl)}/api/v1/admin/users',
      );
      final Object? body = response.data;
      final Object? list = body is Map ? body['users'] : null;
      if (list is! List) {
        return const AdminUsersFailure();
      }
      return AdminUsersLoaded(<AdminUserSummary>[
        for (final Object? item in list)
          AdminUserSummary.fromJson(item! as Map<String, dynamic>),
      ]);
    } on DioException catch (exception) {
      if (exception.response?.statusCode == 403) {
        return const AdminUsersForbidden();
      }
      if (exception.response?.statusCode == 503) {
        return const AdminUsersUnavailable();
      }
      return const AdminUsersFailure();
    } catch (_) {
      return const AdminUsersFailure();
    }
  }

  /// Los bytes de la foto de [userId], o `null` si no tiene (`404`).
  Future<Uint8List?> fetchAvatar({
    required String baseUrl,
    required String userId,
  }) async {
    try {
      final Response<List<int>> response = await _dio.get<List<int>>(
        '${_trim(baseUrl)}/api/v1/users/${Uri.encodeComponent(userId)}/avatar',
        options: Options(responseType: ResponseType.bytes),
      );
      final List<int>? data = response.data;
      return data == null || data.isEmpty ? null : Uint8List.fromList(data);
    } on DioException catch (exception) {
      if (exception.response?.statusCode == 404) {
        return null;
      }
      rethrow;
    }
  }

  static String _trim(String baseUrl) => baseUrl.endsWith('/')
      ? baseUrl.substring(0, baseUrl.length - 1)
      : baseUrl;
}

final Provider<AdminUsersRepository> adminUsersRepositoryProvider =
    Provider<AdminUsersRepository>((Ref ref) {
      return AdminUsersRepository(ref.watch(sessionDioProvider));
    });
