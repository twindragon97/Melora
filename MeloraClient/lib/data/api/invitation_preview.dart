/// Respuesta de `POST /api/v1/invitations/preview` (ADR-0039 §2) y el
/// resultado cerrado que el repositorio entrega a la pantalla.
library;

enum InvitationRole { listener, admin }

enum InvitationInvalidReason { expired, revoked, used }

class InvitationPreview {
  const InvitationPreview({
    required this.isValid,
    this.serverName,
    this.offeredRole,
    this.inviterDisplayName,
    this.reason,
  });

  factory InvitationPreview.fromJson(Map<String, dynamic> json) {
    final Object? role = json['offered_role'];
    final Object? reason = json['reason'];
    return InvitationPreview(
      isValid: json['valid'] == true,
      serverName: json['server_name'] is String
          ? json['server_name'] as String
          : null,
      offeredRole: switch (role) {
        'listener' => InvitationRole.listener,
        'admin' => InvitationRole.admin,
        _ => null,
      },
      inviterDisplayName: json['inviter_display_name'] is String
          ? json['inviter_display_name'] as String
          : null,
      // Un motivo que este cliente no conozca cae a "código no válido".
      reason: switch (reason) {
        'expired' => InvitationInvalidReason.expired,
        'revoked' => InvitationInvalidReason.revoked,
        'used' => InvitationInvalidReason.used,
        _ => null,
      },
    );
  }

  final bool isValid;
  final String? serverName;
  final InvitationRole? offeredRole;
  final String? inviterDisplayName;
  final InvitationInvalidReason? reason;

  /// Un `valid: true` sin rol ni invitador no es medio formulario: es un
  /// servidor que no cumple el contrato. `server_name` es opcional: el
  /// servidor lo omite si no tiene `MELORA_SERVER_NAME`.
  bool get isWellFormed =>
      !isValid ||
      (offeredRole != null && (inviterDisplayName?.isNotEmpty ?? false));
}

sealed class InvitationPreviewResult {
  const InvitationPreviewResult();
}

class InvitationPreviewValid extends InvitationPreviewResult {
  const InvitationPreviewValid({
    required this.serverName,
    required this.offeredRole,
    required this.inviterDisplayName,
    required this.code,
  });

  final String serverName;
  final InvitationRole offeredRole;
  final String inviterDisplayName;

  /// Código canónico que se previsualizó; el registro (C4) lo reutiliza.
  final String code;
}

class InvitationPreviewInvalid extends InvitationPreviewResult {
  const InvitationPreviewInvalid(this.reason);

  /// `null` cuando el código no existe.
  final InvitationInvalidReason? reason;
}

/// `429`: hay que esperar, el código no es culpable.
class InvitationPreviewRateLimited extends InvitationPreviewResult {
  const InvitationPreviewRateLimited(this.retryAfter);

  final Duration retryAfter;
}

/// Sin respuesta, `5xx` o cuerpo que no encaja con el contrato.
class InvitationPreviewFailure extends InvitationPreviewResult {
  const InvitationPreviewFailure();
}
