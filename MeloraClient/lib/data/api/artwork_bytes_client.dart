/// Petición de los bytes de una carátula (m27-artwork §2.6, C3).
///
/// Vive en `lib/data/api/` porque es el único sitio que puede usar `dio`
/// (ADR-0016). Traduce el estado HTTP a un resultado tipado y lee el
/// `Retry-After`; no guarda nada.
library;

import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'auth_repository.dart' show sessionDioProvider;

const Duration _defaultPendingRetryAfter = Duration(seconds: 5);
const Duration _defaultRateLimitRetryAfter = Duration(seconds: 10);
const Duration _maxRetryAfter = Duration(minutes: 5);

sealed class ArtworkLoadResult {
  const ArtworkLoadResult();
}

class ArtworkBytes extends ArtworkLoadResult {
  const ArtworkBytes(this.bytes, {this.fromDisk = false});
  final Uint8List bytes;
  final bool fromDisk;
}

/// `404 artwork.pending` (o 404 sin código): volver a pedir tras [retryAfter].
class ArtworkPending extends ArtworkLoadResult {
  const ArtworkPending(this.retryAfter);
  final Duration retryAfter;
}

/// `404 artwork.unavailable`: definitivo.
class ArtworkUnavailable extends ArtworkLoadResult {
  const ArtworkUnavailable();
}

/// `429`: esperar [retryAfter] sin pedir más.
class ArtworkRateLimited extends ArtworkLoadResult {
  const ArtworkRateLimited(this.retryAfter);
  final Duration retryAfter;
}

/// `401`: ticket o sesión inválidos; hay que renovar la URL.
class ArtworkUnauthorized extends ArtworkLoadResult {
  const ArtworkUnauthorized();
}

/// Clave no válida, perfil sin URL, red caída o respuesta inesperada.
class ArtworkFailed extends ArtworkLoadResult {
  const ArtworkFailed(this.reason);
  final String reason;
}

class ArtworkBytesClient {
  const ArtworkBytesClient(this._dio);

  final Dio _dio;

  Future<ArtworkLoadResult> fetch(String url) async {
    final Response<List<int>> response;
    try {
      response = await _dio.get<List<int>>(
        url,
        options: Options(
          responseType: ResponseType.bytes,
          validateStatus: (_) => true,
        ),
      );
    } on DioException catch (error) {
      // El mensaje de DioException puede llevar la URL con el ticket.
      return ArtworkFailed('red: ${error.type.name}');
    }
    final int? status = response.statusCode;
    final List<int> body = response.data ?? const <int>[];
    switch (status) {
      case 200:
        if (body.isEmpty) return const ArtworkFailed('respuesta vacía');
        return ArtworkBytes(Uint8List.fromList(body));
      case 401:
        return const ArtworkUnauthorized();
      case 404:
        if (_errorCode(body) == 'artwork.unavailable') {
          return const ArtworkUnavailable();
        }
        return ArtworkPending(
          _retryAfter(response.headers, _defaultPendingRetryAfter),
        );
      case 429:
        return ArtworkRateLimited(
          _retryAfter(response.headers, _defaultRateLimitRetryAfter),
        );
      default:
        return ArtworkFailed('estado $status');
    }
  }

  static String? _errorCode(List<int> body) {
    try {
      final Object? decoded = jsonDecode(utf8.decode(body));
      final Object? code = decoded is Map ? decoded['code'] : null;
      return code is String ? code : null;
    } on FormatException {
      return null;
    }
  }

  static Duration _retryAfter(Headers headers, Duration fallback) {
    final int? seconds = int.tryParse(headers.value('retry-after') ?? '');
    if (seconds == null || seconds < 0) return fallback;
    final Duration parsed = Duration(seconds: seconds);
    return parsed > _maxRetryAfter ? _maxRetryAfter : parsed;
  }
}

/// Cliente de bytes sobre el `Dio` de la sesión (`Bearer` y refresco incluidos).
final Provider<ArtworkBytesClient> artworkBytesClientProvider =
    Provider<ArtworkBytesClient>(
      (Ref ref) => ArtworkBytesClient(ref.watch(sessionDioProvider)),
    );
