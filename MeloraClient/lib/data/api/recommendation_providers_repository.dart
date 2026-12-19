/// Repositorio de `GET /api/v1/me/recommendation-providers`: qué servicios de
/// recomendación ofrece el servidor a la cuenta y en qué estado están.
///
/// Un servidor anterior no tiene la ruta (404): el resultado es
/// [RecommendationProvidersNotSupported] y la pantalla se comporta como antes.
/// Cualquier otro fallo es [RecommendationProvidersUnavailable].
/// Los ids que este cliente no conoce se ignoran sin invalidar la lista.
library;

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'auth_repository.dart' show sessionDioProvider;

enum RecommendationProviderId { lastfm, listenbrainz }

enum RecommendationProviderState { active, paused, unavailable }

class RecommendationProvider {
  const RecommendationProvider({
    required this.id,
    required this.state,
    this.capabilities = const <String>[],
  });

  final RecommendationProviderId id;
  final RecommendationProviderState state;
  final List<String> capabilities;

  static const Map<String, RecommendationProviderId> _ids =
      <String, RecommendationProviderId>{
        'lastfm': RecommendationProviderId.lastfm,
        'listenbrainz': RecommendationProviderId.listenbrainz,
      };

  /// `null` si el id no es de los que este cliente conoce o la entrada no
  /// tiene forma de proveedor. Un estado desconocido cuenta como `unavailable`:
  /// el proveedor existe, pero no se sabe usarlo.
  static RecommendationProvider? fromJson(Object? json) {
    if (json is! Map<String, dynamic>) {
      return null;
    }
    final RecommendationProviderId? id = _ids[json['id']];
    if (id == null) {
      return null;
    }
    final Object? capabilities = json['capabilities'];
    return RecommendationProvider(
      id: id,
      state: switch (json['state']) {
        'active' => RecommendationProviderState.active,
        'paused' => RecommendationProviderState.paused,
        _ => RecommendationProviderState.unavailable,
      },
      capabilities: capabilities is List<dynamic>
          ? <String>[
              for (final Object? item in capabilities)
                if (item is String) item,
            ]
          : const <String>[],
    );
  }
}

sealed class RecommendationProvidersResult {
  const RecommendationProvidersResult();
}

class RecommendationProvidersLoaded extends RecommendationProvidersResult {
  const RecommendationProvidersLoaded(this.providers);

  final List<RecommendationProvider> providers;

  /// `null` si el cuerpo no trae la lista `providers`.
  static RecommendationProvidersLoaded? fromJson(Object? json) {
    final Object? list = json is Map<String, dynamic>
        ? json['providers']
        : null;
    if (list is! List<dynamic>) {
      return null;
    }
    return RecommendationProvidersLoaded(<RecommendationProvider>[
      for (final Object? item in list)
        if (RecommendationProvider.fromJson(item)
            case final RecommendationProvider provider)
          provider,
    ]);
  }

  RecommendationProvider? byId(RecommendationProviderId id) {
    for (final RecommendationProvider provider in providers) {
      if (provider.id == id) {
        return provider;
      }
    }
    return null;
  }
}

/// Servidor anterior: no tiene la ruta (404) y sólo conoce Last.fm.
class RecommendationProvidersNotSupported
    extends RecommendationProvidersResult {
  const RecommendationProvidersNotSupported();
}

/// El servidor tiene la ruta pero no hay lista utilizable: error del servidor,
/// red caída o un cuerpo que no es el contrato. No es «servidor anterior».
class RecommendationProvidersUnavailable extends RecommendationProvidersResult {
  const RecommendationProvidersUnavailable();
}

abstract class RecommendationProvidersRepository {
  Future<RecommendationProvidersResult> fetchProviders({
    required String baseUrl,
  });
}

class DioRecommendationProvidersRepository
    implements RecommendationProvidersRepository {
  const DioRecommendationProvidersRepository(this._dio);

  final Dio _dio;

  @override
  Future<RecommendationProvidersResult> fetchProviders({
    required String baseUrl,
  }) async {
    final String root = baseUrl.endsWith('/')
        ? baseUrl.substring(0, baseUrl.length - 1)
        : baseUrl;
    try {
      final Response<dynamic> response = await _dio.get<dynamic>(
        '$root/api/v1/me/recommendation-providers',
      );
      return RecommendationProvidersLoaded.fromJson(response.data) ??
          const RecommendationProvidersUnavailable();
    } on DioException catch (error) {
      if (error.response?.statusCode == 404) {
        return const RecommendationProvidersNotSupported();
      }
      return const RecommendationProvidersUnavailable();
    }
  }
}

final Provider<RecommendationProvidersRepository>
recommendationProvidersRepositoryProvider =
    Provider<RecommendationProvidersRepository>((Ref ref) {
      return DioRecommendationProvidersRepository(
        ref.watch(sessionDioProvider),
      );
    });
