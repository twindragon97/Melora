/// Servicios de recomendación que el servidor ofrece a la cuenta
/// (`GET /me/recommendation-providers`). Se relee al abrir la pantalla y al
/// cambiar de servidor o de usuario.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/recommendation_providers_repository.dart';
import 'session_controller.dart';

final FutureProvider<RecommendationProvidersResult>
recommendationProvidersProvider =
    FutureProvider.autoDispose<RecommendationProvidersResult>((Ref ref) {
      final String? baseUrl = ref.watch(
        sessionControllerProvider.select((SessionState s) => s.server?.url),
      );
      // Una respuesta pedida por la cuenta anterior no debe llegar a la
      // pantalla de la siguiente.
      ref.watch(
        sessionControllerProvider.select((SessionState s) => s.user?.id),
      );
      if (baseUrl == null) {
        return const RecommendationProvidersUnavailable();
      }
      return ref
          .watch(recommendationProvidersRepositoryProvider)
          .fetchProviders(baseUrl: baseUrl);
    });
