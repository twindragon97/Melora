/// Renovación en lote de tickets de carátula con `POST /api/v1/media/tickets`
/// (m27-artwork §1.8, §2.5, C2b).
///
/// Mismo patrón que `media_tickets_repository.dart`: reutiliza el `Dio` de
/// sesión, así que `SessionInterceptor` adjunta el `Bearer` y refresca la
/// sesión. La respuesta trae un elemento por id pedido, con la forma de
/// `artwork.changed` (§2.5), y se fusiona en el [ArtworkStore]; un id
/// desconocido llega como `pending` y se fusiona como cualquier otro.
///
/// No lanza nunca: un fallo se devuelve como [ArtworkRenewalFailure] y deja
/// intacto lo que ese lote habría fusionado. No reintenta ni espera: quien
/// llame decide qué hacer con [ArtworkRenewalFailure.retryAfter].
library;

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../domain/server_artwork.dart';
import '../../state/artwork_store.dart';
import 'auth_repository.dart' show sessionDioProvider;

/// Tope de ids por petición (§1.8: de 1 a 200).
const int kArtworkRenewalBatchSize = 200;

enum ArtworkRenewalErrorCode {
  /// `429`: el servidor pide esperar; ver [ArtworkRenewalFailure.retryAfter].
  rateLimited,

  /// Sin respuesta, o un estado de error distinto de `429`.
  network,

  /// La respuesta llegó pero el cuerpo no encaja con el contrato.
  invalidResponse,
}

sealed class ArtworkRenewalResult {
  const ArtworkRenewalResult();
}

class ArtworkRenewalSuccess extends ArtworkRenewalResult {
  const ArtworkRenewalSuccess({required this.mergedCount});

  /// Cuántos elementos válidos se fusionaron en el almacén.
  final int mergedCount;
}

class ArtworkRenewalFailure extends ArtworkRenewalResult {
  const ArtworkRenewalFailure(this.code, {this.retryAfter});

  final ArtworkRenewalErrorCode code;

  /// Solo con [ArtworkRenewalErrorCode.rateLimited] y una cabecera
  /// `Retry-After` en segundos.
  final Duration? retryAfter;
}

abstract class ArtworkTicketsRepository {
  /// Renueva [artworkIds] en lotes de [kArtworkRenewalBatchSize] y fusiona
  /// cada lote en cuanto llega. Si un lote falla se detiene: los lotes
  /// anteriores ya están fusionados, el fallido y los siguientes no.
  Future<ArtworkRenewalResult> renew({
    required String baseUrl,
    required Iterable<String> artworkIds,
  });
}

class DioArtworkTicketsRepository implements ArtworkTicketsRepository {
  const DioArtworkTicketsRepository(this._dio, this._store);

  final Dio _dio;
  final ArtworkStore _store;

  @override
  Future<ArtworkRenewalResult> renew({
    required String baseUrl,
    required Iterable<String> artworkIds,
  }) async {
    final List<String> ids = artworkIds.toSet().toList(growable: false);
    int merged = 0;
    // RA3-2: una respuesta que llega tras un cierre de sesión es del usuario
    // anterior y no se fusiona en el almacén del siguiente.
    final int epoch = _store.epoch;
    for (int start = 0; start < ids.length; start += kArtworkRenewalBatchSize) {
      final int end = start + kArtworkRenewalBatchSize < ids.length
          ? start + kArtworkRenewalBatchSize
          : ids.length;
      final Object outcome = await _renewBatch(
        baseUrl,
        ids.sublist(start, end),
      );
      if (outcome is ArtworkRenewalFailure) return outcome;
      final List<ServerArtwork> batch = outcome as List<ServerArtwork>;
      if (!_store.mergeAllIfEpoch(epoch, batch)) break;
      merged += batch.length;
    }
    return ArtworkRenewalSuccess(mergedCount: merged);
  }

  /// La lista parseada del lote, o un [ArtworkRenewalFailure].
  Future<Object> _renewBatch(String baseUrl, List<String> ids) async {
    try {
      final Response<dynamic> response = await _dio.post<dynamic>(
        '${_trim(baseUrl)}/api/v1/media/tickets',
        data: <String, dynamic>{
          'items': <Map<String, dynamic>>[
            <String, dynamic>{'kind': 'artwork', 'artwork_ids': ids},
          ],
        },
      );
      final Object? body = response.data;
      final Object? rawItems = body is Map ? body['artworks'] : null;
      if (rawItems is! List) {
        return const ArtworkRenewalFailure(
          ArtworkRenewalErrorCode.invalidResponse,
        );
      }
      return <ServerArtwork>[
        for (final Object? item in rawItems)
          if (ServerArtwork.tryParse(item) case final ServerArtwork parsed)
            parsed,
      ];
    } on DioException catch (exception) {
      return _translate(exception);
    } catch (_) {
      return const ArtworkRenewalFailure(
        ArtworkRenewalErrorCode.invalidResponse,
      );
    }
  }

  ArtworkRenewalFailure _translate(DioException exception) {
    final Response<dynamic>? response = exception.response;
    if (response?.statusCode == 429) {
      final String? header = response!.headers.value('retry-after');
      final int? seconds = header == null ? null : int.tryParse(header.trim());
      return ArtworkRenewalFailure(
        ArtworkRenewalErrorCode.rateLimited,
        retryAfter: seconds == null || seconds < 0
            ? null
            : Duration(seconds: seconds),
      );
    }
    return const ArtworkRenewalFailure(ArtworkRenewalErrorCode.network);
  }
}

String _trim(String baseUrl) =>
    baseUrl.endsWith('/') ? baseUrl.substring(0, baseUrl.length - 1) : baseUrl;

final Provider<ArtworkTicketsRepository> artworkTicketsRepositoryProvider =
    Provider<ArtworkTicketsRepository>((Ref ref) {
      return DioArtworkTicketsRepository(
        ref.watch(sessionDioProvider),
        ref.read(artworkStoreProvider.notifier),
      );
    });
