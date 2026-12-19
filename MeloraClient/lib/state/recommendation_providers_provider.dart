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

/// Si la instancia ofrece Last.fm, para decidir si Inicio propone vincularlo.
/// Mientras la lista no ha llegado no se ofrece (evita que el botón aparezca y
/// desaparezca); con un servidor sin la ruta se ofrece, como siempre.
final Provider<bool> instanceOffersLastFmProvider = Provider.autoDispose<bool>((
  Ref ref,
) {
  return switch (ref.watch(recommendationProvidersProvider).value) {
    null => false,
    RecommendationProvidersUnavailable() => true,
    final RecommendationProvidersLoaded loaded =>
      (loaded.byId(RecommendationProviderId.lastfm)?.state ??
              RecommendationProviderState.unavailable) !=
          RecommendationProviderState.unavailable,
  };
});
