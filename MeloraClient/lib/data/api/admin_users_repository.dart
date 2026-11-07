/// Administración de cuentas: `GET /api/v1/admin/users` (requiere
/// `users.read`) y la foto ajena `GET /api/v1/users/{id}/avatar`, M24a-2 C1.
///
/// Vive en `data/api/` porque es el único sitio que puede usar `dio`
/// (ADR-0016). Traduce HTTP a resultados cerrados y nunca lanza, salvo
/// [AdminUsersRepository.fetchAvatar], que deja pasar lo que no sea 404 para
/// que no se cachee como «sin foto».
library;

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

class AdminUsersRepository {
  const AdminUsersRepository(this._dio);

  final Dio _dio;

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
        '${_trim(baseUrl)}/api/v1/users/$userId/avatar',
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
