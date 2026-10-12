/// Repositorio de `POST /api/v1/media/tickets` (ADR-0011 §7.2, M17 P7).
///
/// Mismo patrón que `matching_repository.dart` y `downloads_repository.dart`:
/// reutiliza el `Dio` de sesión, así que `SessionInterceptor` adjunta el
/// `Bearer` y refresca el token de sesión sin nada adicional aquí.
///
/// Esto pide **el ticket**, no los bytes de audio: la respuesta trae una URL
/// que el motor de reproducción pide directamente (ADR-0016 §final, "la red
/// del audio es del paquete de reproducción, no de esta capa"), con su
/// propio cliente HTTP, nunca con este `Dio`.
library;

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'auth_repository.dart' show sessionDioProvider;
import 'media_tickets_responses.dart';

/// Perfiles aceptados en v1 (ADR-0011 §7.2): `original` y `high`, nada más.
/// P7 solo pide `original` -- la preferencia de calidad (D-72) es de una
/// fase posterior.
const String kDefaultAudioTicketProfile = 'original';

enum MediaTicketsErrorCode {
  /// `403`: la cuenta no tiene `playback.use`.
  forbidden,

  /// Sin respuesta, o un error sin cuerpo interpretable.
  network,

  /// La respuesta llegó pero el cuerpo no encaja con el contrato.
  invalidResponse,
}

sealed class MediaTicketsResult {
  const MediaTicketsResult();
}

class MediaTicketsSuccess extends MediaTicketsResult {
  const MediaTicketsSuccess(this.response);

  final MediaTicketsResponse response;
}

class MediaTicketsFailure extends MediaTicketsResult {
  const MediaTicketsFailure(this.code);

  final MediaTicketsErrorCode code;
}

abstract class MediaTicketsRepository {
  /// Pide un ticket de audio para [assetId]. Un solo elemento por llamada:
  /// P7 reproduce una pista a la vez, así que el lote de hasta 50 del
  /// contrato no hace falta todavía.
  Future<MediaTicketsResult> requestAudioTicket({
    required String baseUrl,
    required String assetId,
    String profile = kDefaultAudioTicketProfile,
  });
}

class DioMediaTicketsRepository implements MediaTicketsRepository {
  const DioMediaTicketsRepository(this._dio);

  final Dio _dio;

  @override
  Future<MediaTicketsResult> requestAudioTicket({
    required String baseUrl,
    required String assetId,
    String profile = kDefaultAudioTicketProfile,
  }) async {
    try {
      final Response<dynamic> response = await _dio.post<dynamic>(
        '${_trim(baseUrl)}/api/v1/media/tickets',
        data: <String, dynamic>{
          'items': <Map<String, dynamic>>[
            <String, dynamic>{
              'kind': 'audio',
              'asset_id': assetId,
              'profile': profile,
            },
          ],
        },
      );
      final Map<String, dynamic>? body = _asJsonMap(response.data);
      if (body == null) {
        return const MediaTicketsFailure(MediaTicketsErrorCode.invalidResponse);
      }
      return MediaTicketsSuccess(MediaTicketsResponse.fromJson(body));
    } on DioException catch (exception) {
      return MediaTicketsFailure(_translate(exception));
    } catch (_) {
      return const MediaTicketsFailure(MediaTicketsErrorCode.invalidResponse);
    }
  }

  MediaTicketsErrorCode _translate(DioException exception) {
    final Response<dynamic>? response = exception.response;
    if (response == null) {
      return MediaTicketsErrorCode.network;
    }
    if (response.statusCode == 403) {
      return MediaTicketsErrorCode.forbidden;
    }
    return MediaTicketsErrorCode.network;
  }
}

String _trim(String baseUrl) =>
    baseUrl.endsWith('/') ? baseUrl.substring(0, baseUrl.length - 1) : baseUrl;

Map<String, dynamic>? _asJsonMap(Object? data) =>
    data is Map<String, dynamic> ? data : null;

final Provider<MediaTicketsRepository> mediaTicketsRepositoryProvider =
    Provider<MediaTicketsRepository>((Ref ref) {
      return DioMediaTicketsRepository(ref.watch(sessionDioProvider));
    });
