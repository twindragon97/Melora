/// Invitaciones pendientes: `GET /api/v1/admin/invitations` y
/// `DELETE /api/v1/admin/invitations/{id}` (permiso `invitations.manage`),
/// M24a-3 C1. Contrato en `docs/specifications/m24a-users.md` §4.3.
///
/// Vive en `data/api/` porque es el único sitio que puede usar `dio`
/// (ADR-0016). Traduce HTTP a resultados cerrados y nunca lanza.
library;

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../domain/user.dart';
import 'admin_users_repository.dart'
    show
        AdminActionDone,
        AdminActionFailure,
        AdminActionRejected,
        AdminActionResult;
import 'auth_repository.dart' show sessionDioProvider;

/// Una invitación sin canjear. El enlace no está: el servidor solo lo enseña al
/// crearla.
class PendingInvitation {
  const PendingInvitation({
    required this.id,
    required this.role,
    required this.createdByUserId,
    required this.createdByName,
    required this.createdAt,
    required this.expiresAt,
  });

  /// Lanza si falta un campo obligatorio; el repositorio lo traduce a fallo.
  factory PendingInvitation.fromJson(Map<String, dynamic> json) {
    final Map<String, dynamic> createdBy =
        json['created_by'] as Map<String, dynamic>;
    return PendingInvitation(
      id: json['id'] as String,
      role: json['role'] == 'admin' ? Role.admin : Role.listener,
      createdByUserId: createdBy['user_id'] as String,
      createdByName: createdBy['display_name'] as String,
      createdAt: DateTime.parse(json['created_at'] as String),
      expiresAt: DateTime.parse(json['expires_at'] as String),
    );
  }

  final String id;
  final Role role;
  final String createdByUserId;
  final String createdByName;
  final DateTime createdAt;
  final DateTime expiresAt;
}

sealed class PendingInvitationsResult {
  const PendingInvitationsResult();
}

/// `200`, ya ordenadas por `created_at` descendente.
class PendingInvitationsLoaded extends PendingInvitationsResult {
  const PendingInvitationsLoaded(this.invitations);
  final List<PendingInvitation> invitations;
}

/// `403`: la sesión ya no tiene `invitations.manage`.
class PendingInvitationsForbidden extends PendingInvitationsResult {
  const PendingInvitationsForbidden();
}

/// `503`.
class PendingInvitationsUnavailable extends PendingInvitationsResult {
  const PendingInvitationsUnavailable();
}

/// Sin respuesta, cuerpo ilegible o un código que este cliente no conoce.
class PendingInvitationsFailure extends PendingInvitationsResult {
  const PendingInvitationsFailure();
}

class AdminInvitationsRepository {
  const AdminInvitationsRepository(this._dio);

  final Dio _dio;

  Future<PendingInvitationsResult> fetchPending({
    required String baseUrl,
  }) async {
    try {
      final Response<dynamic> response = await _dio.get<dynamic>(
        '${_trim(baseUrl)}/api/v1/admin/invitations',
      );
      final Object? body = response.data;
      final Object? list = body is Map ? body['invitations'] : null;
      if (list is! List) {
        return const PendingInvitationsFailure();
      }
      return PendingInvitationsLoaded(<PendingInvitation>[
        for (final Object? item in list)
          PendingInvitation.fromJson(item! as Map<String, dynamic>),
      ]);
    } on DioException catch (exception) {
      return switch (exception.response?.statusCode) {
        403 => const PendingInvitationsForbidden(),
        503 => const PendingInvitationsUnavailable(),
        _ => const PendingInvitationsFailure(),
      };
    } catch (_) {
      return const PendingInvitationsFailure();
    }
  }

  /// `204` es hecho; `404 invitations.not_found` (ya no está pendiente o no es
  /// suya) llega como [AdminActionRejected] con `status` 404.
  Future<AdminActionResult> revoke({
    required String baseUrl,
    required String invitationId,
  }) async {
    try {
      await _dio.delete<dynamic>(
        '${_trim(baseUrl)}/api/v1/admin/invitations/'
        '${Uri.encodeComponent(invitationId)}',
      );
      return const AdminActionDone();
    } on DioException catch (exception) {
      final int? status = exception.response?.statusCode;
      return status == null
          ? const AdminActionFailure()
          : AdminActionRejected(status: status);
    } catch (_) {
      return const AdminActionFailure();
    }
  }

  static String _trim(String baseUrl) => baseUrl.endsWith('/')
      ? baseUrl.substring(0, baseUrl.length - 1)
      : baseUrl;
}

final Provider<AdminInvitationsRepository> adminInvitationsRepositoryProvider =
    Provider<AdminInvitationsRepository>((Ref ref) {
      return AdminInvitationsRepository(ref.watch(sessionDioProvider));
    });
