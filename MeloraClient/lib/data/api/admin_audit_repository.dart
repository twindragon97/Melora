/// Registro de auditoría: `GET /api/v1/admin/audit` (requiere `audit.read`),
/// M24a-2 C4. Solo lectura.
///
/// Vive en `data/api/` porque es el único sitio que puede usar `dio`
/// (ADR-0016). Traduce HTTP a resultados cerrados y nunca lanza.
library;

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'auth_repository.dart' show sessionDioProvider;

/// Quién hizo algo o a quién se le hizo. Una persona seudonimizada llega solo
/// con [pseudonym]: el servidor omite las claves de identidad, y aquí
/// [displayName] queda `null` en ese caso.
class AuditPerson {
  const AuditPerson({this.displayName, this.pseudonym, this.roleAtTime});

  factory AuditPerson.fromJson(Map<String, dynamic> json) => AuditPerson(
    displayName: json['display_name'] as String?,
    pseudonym: json['pseudonym'] as String?,
    roleAtTime: json['role_at_time'] as String?,
  );

  final String? displayName;
  final String? pseudonym;
  final String? roleAtTime;

  bool get isPseudonymized => pseudonym != null;
}

class AuditResource {
  const AuditResource({required this.type, this.id});

  final String type;
  final String? id;
}

class AuditEvent {
  const AuditEvent({
    required this.id,
    required this.occurredAt,
    required this.action,
    required this.actorKind,
    required this.actor,
    required this.targetUser,
    required this.resource,
    required this.changeSummary,
    required this.reason,
    required this.reasonRedacted,
  });

  /// Lanza si falta un campo obligatorio; el repositorio lo traduce a fallo.
  factory AuditEvent.fromJson(Map<String, dynamic> json) {
    final Map<String, dynamic> actor = json['actor'] as Map<String, dynamic>;
    final Map<String, dynamic>? target =
        json['target_user'] as Map<String, dynamic>?;
    final Map<String, dynamic>? resource =
        json['resource'] as Map<String, dynamic>?;
    return AuditEvent(
      id: json['id'] as String,
      occurredAt: DateTime.parse(json['occurred_at'] as String),
      action: json['action'] as String,
      actorKind: actor['kind'] as String? ?? 'user',
      actor: AuditPerson.fromJson(actor),
      targetUser: target == null ? null : AuditPerson.fromJson(target),
      resource: resource == null
          ? null
          : AuditResource(
              type: resource['type'] as String,
              id: resource['id'] as String?,
            ),
      changeSummary:
          (json['change_summary'] as Map<String, dynamic>?) ??
          const <String, dynamic>{},
      reason: json['reason'] as String?,
      reasonRedacted: json['reason_redacted'] as bool? ?? false,
    );
  }

  final String id;
  final DateTime occurredAt;
  final String action;

  /// `user` o `system` (lo que diga el servidor).
  final String actorKind;
  final AuditPerson actor;
  final AuditPerson? targetUser;
  final AuditResource? resource;
  final Map<String, dynamic> changeSummary;
  final String? reason;
  final bool reasonRedacted;
}

sealed class AuditPageResult {
  const AuditPageResult();
}

/// `200`: los eventos en el orden del servidor y el cursor de la página
/// siguiente (`null` si no hay más).
class AuditPageLoaded extends AuditPageResult {
  const AuditPageLoaded({required this.events, required this.nextCursor});
  final List<AuditEvent> events;
  final String? nextCursor;
}

/// `403`: la sesión ya no tiene `audit.read`.
class AuditPageForbidden extends AuditPageResult {
  const AuditPageForbidden();
}

/// `503 unavailable`.
class AuditPageUnavailable extends AuditPageResult {
  const AuditPageUnavailable();
}

/// Sin respuesta, cuerpo ilegible o un código que este cliente no conoce.
class AuditPageFailure extends AuditPageResult {
  const AuditPageFailure();
}

class AdminAuditRepository {
  const AdminAuditRepository(this._dio);

  final Dio _dio;

  /// [occurredFrom] se envía en UTC con zona (`Z`): el servidor exige zona.
  Future<AuditPageResult> fetch({
    required String baseUrl,
    String? actionFamily,
    DateTime? occurredFrom,
    String? cursor,
  }) async {
    final String root = baseUrl.endsWith('/')
        ? baseUrl.substring(0, baseUrl.length - 1)
        : baseUrl;
    try {
      final Response<dynamic> response = await _dio.get<dynamic>(
        '$root/api/v1/admin/audit',
        queryParameters: <String, Object>{
          'action_family': ?actionFamily,
          'occurred_from': ?occurredFrom?.toUtc().toIso8601String(),
          'cursor': ?cursor,
        },
      );
      final Object? body = response.data;
      final Object? items = body is Map ? body['items'] : null;
      if (items is! List) {
        return const AuditPageFailure();
      }
      final Object? next = (body as Map)['next_cursor'];
      return AuditPageLoaded(
        events: <AuditEvent>[
          for (final Object? item in items)
            AuditEvent.fromJson(item! as Map<String, dynamic>),
        ],
        nextCursor: next is String ? next : null,
      );
    } on DioException catch (exception) {
      return switch (exception.response?.statusCode) {
        403 => const AuditPageForbidden(),
        503 => const AuditPageUnavailable(),
        _ => const AuditPageFailure(),
      };
    } catch (_) {
      return const AuditPageFailure();
    }
  }
}

final Provider<AdminAuditRepository> adminAuditRepositoryProvider =
    Provider<AdminAuditRepository>((Ref ref) {
      return AdminAuditRepository(ref.watch(sessionDioProvider));
    });
