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

/// Respuesta `201` de crear una invitación. [code] y [link] son el secreto: el
/// servidor solo los da aquí, así que no se imprimen ni se guardan en estado
/// que sobreviva a la pantalla que los enseña.
class CreatedInvitation {
  const CreatedInvitation({
    required this.id,
    required this.code,
    required this.link,
    required this.expiresAt,
    required this.role,
    required this.linkUsesPublicUrl,
  });

  /// Lanza si falta un campo obligatorio; el repositorio lo traduce a fallo.
  factory CreatedInvitation.fromJson(Map<String, dynamic> json) {
    return CreatedInvitation(
      id: json['id'] as String,
      code: json['code'] as String,
      link: json['link'] as String,
      expiresAt: DateTime.parse(json['expires_at'] as String),
      role: json['role'] == 'admin' ? Role.admin : Role.listener,
      linkUsesPublicUrl: json['link_uses_public_url'] as bool,
    );
  }

  final String id;
  final String code;
  final String link;
  final DateTime expiresAt;
  final Role role;
  final bool linkUsesPublicUrl;

  @override
  String toString() => 'CreatedInvitation($id)';
}

sealed class CreateInvitationResult {
  const CreateInvitationResult();
}

class InvitationCreated extends CreateInvitationResult {
  const InvitationCreated(this.invitation);
  final CreatedInvitation invitation;
}

/// `400 invitations.base_url_invalid`.
class InvitationBaseUrlInvalid extends CreateInvitationResult {
  const InvitationBaseUrlInvalid();
}

/// `403 invitations.role_not_offerable`: p. ej. un Admin pidiendo Admin.
class InvitationRoleNotOfferable extends CreateInvitationResult {
  const InvitationRoleNotOfferable();
}

/// `503 journal.unavailable`: no se pudo anotar la creación, así que el
/// servidor no la hizo.
class InvitationJournalUnavailable extends CreateInvitationResult {
  const InvitationJournalUnavailable();
}

/// Sin respuesta, cuerpo ilegible o un código que este cliente no conoce.
class InvitationCreateFailure extends CreateInvitationResult {
  const InvitationCreateFailure();
}

class AdminInvitationsRepository {
  const AdminInvitationsRepository(this._dio);

  final Dio _dio;

  /// `POST /api/v1/admin/invitations`. [clientBaseUrl] es la dirección del
  /// servidor tal como la guardó la app, sin ruta.
  Future<CreateInvitationResult> create({
    required String baseUrl,
    required Role role,
    required int expiresInDays,
    required String clientBaseUrl,
  }) async {
    try {
      final Response<dynamic> response = await _dio.post<dynamic>(
        '${_trim(baseUrl)}/api/v1/admin/invitations',
        data: <String, Object>{
          'role': role == Role.admin ? 'admin' : 'listener',
          'expires_in_days': expiresInDays,
          'client_base_url': _trim(clientBaseUrl),
        },
      );
      return InvitationCreated(
        CreatedInvitation.fromJson(response.data as Map<String, dynamic>),
      );
    } on DioException catch (exception) {
      final Object? body = exception.response?.data;
      final Object? code = body is Map ? body['code'] : null;
      return switch ((exception.response?.statusCode, code)) {
        (400, 'invitations.base_url_invalid') =>
          const InvitationBaseUrlInvalid(),
        (403, 'invitations.role_not_offerable') =>
          const InvitationRoleNotOfferable(),
        (503, _) => const InvitationJournalUnavailable(),
        _ => const InvitationCreateFailure(),
      };
    } catch (_) {
      return const InvitationCreateFailure();
    }
  }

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
