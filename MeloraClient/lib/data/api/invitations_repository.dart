/// Invitaciones sin sesión (`POST /api/v1/invitations/preview`, ADR-0039 §2).
/// Pública: va por el `Dio` de login, sin `SessionInterceptor`, igual que
/// `AuthRepository.login`.
library;

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'auth_repository.dart';
import 'invitation_preview.dart';

abstract class InvitationsRepository {
  /// [code] ya viene normalizado (`normalizeInviteCode`). Nunca lanza.
  Future<InvitationPreviewResult> preview({
    required String baseUrl,
    required String code,
  });
}

class DioInvitationsRepository implements InvitationsRepository {
  const DioInvitationsRepository(this._dio);

  final Dio _dio;

  @override
  Future<InvitationPreviewResult> preview({
    required String baseUrl,
    required String code,
  }) async {
    try {
      final Response<dynamic> response = await _dio.post<dynamic>(
        '${_trim(baseUrl)}/api/v1/invitations/preview',
        data: <String, dynamic>{'code': code},
      );
      final Object? body = response.data;
      if (body is! Map<String, dynamic>) {
        return const InvitationPreviewFailure();
      }
      final InvitationPreview parsed = InvitationPreview.fromJson(body);
      if (!parsed.isWellFormed) {
        return const InvitationPreviewFailure();
      }
      if (!parsed.isValid) {
        return InvitationPreviewInvalid(parsed.reason);
      }
      return InvitationPreviewValid(
        serverName: (parsed.serverName?.isNotEmpty ?? false)
            ? parsed.serverName!
            : _hostOf(baseUrl),
        offeredRole: parsed.offeredRole!,
        inviterDisplayName: parsed.inviterDisplayName!,
        code: code,
      );
    } on DioException catch (exception) {
      final Response<dynamic>? response = exception.response;
      if (response?.statusCode == 429) {
        return InvitationPreviewRateLimited(_retryAfter(response!));
      }
      return const InvitationPreviewFailure();
    } catch (_) {
      return const InvitationPreviewFailure();
    }
  }

  Duration _retryAfter(Response<dynamic> response) {
    final String? header = response.headers.value('retry-after');
    final int? seconds = header == null ? null : int.tryParse(header.trim());
    if (seconds == null || seconds < 0) {
      return kDefaultLoginRetryAfter;
    }
    return Duration(seconds: seconds);
  }

  /// Etiqueta de respaldo cuando el servidor omite `server_name` (sin
  /// `MELORA_SERVER_NAME`). Misma regla que `_hostOf` de login_screen.dart.
  String _hostOf(String url) {
    final String host = Uri.tryParse(url)?.host ?? '';
    return host.isNotEmpty ? host : url;
  }

  String _trim(String baseUrl) => baseUrl.endsWith('/')
      ? baseUrl.substring(0, baseUrl.length - 1)
      : baseUrl;
}

final Provider<InvitationsRepository> invitationsRepositoryProvider =
    Provider<InvitationsRepository>((Ref ref) {
      return DioInvitationsRepository(ref.watch(loginDioProvider));
    });
