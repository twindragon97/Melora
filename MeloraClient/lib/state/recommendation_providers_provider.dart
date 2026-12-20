/// Servicios de recomendación que el servidor ofrece a la cuenta
/// (`GET /me/recommendation-providers`). Se relee al abrir la pantalla y al
/// cambiar de servidor o de usuario.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/recommendation_providers_repository.dart';
import '../domain/lastfm.dart';
import 'lastfm_controller.dart';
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

/// El servicio está listado y trabaja (activo o en pausa). Sin lista cargada
/// no se sabe, y cuenta como que no.
bool isProviderWorking(
  RecommendationProvidersResult? result,
  RecommendationProviderId id,
) {
  if (result is! RecommendationProvidersLoaded) {
    return false;
  }
  final RecommendationProviderState? state = result.byId(id)?.state;
  return state == RecommendationProviderState.active ||
      state == RecommendationProviderState.paused;
}

/// Si un mix de género lleva el crédito de ListenBrainz: el servicio está
/// activo o en pausa, porque en pausa sus datos ya se usaron en el mix.
final Provider<bool> showsListenBrainzAttributionProvider =
    Provider.autoDispose<bool>((Ref ref) {
      final RecommendationProvidersResult? result = ref
          .watch(recommendationProvidersProvider)
          .asData
          ?.value;
      return isProviderWorking(result, RecommendationProviderId.listenbrainz);
    });

/// Si un mix (su página o la fila de Inicio) lleva «Powered by Last.fm»: el
/// servidor es anterior y sólo conoce Last.fm, o la cuenta tiene Last.fm
/// vinculado y el servicio trabaja en la lista (en pausa, sus mixes ya
/// publicados llevan datos de Last.fm). Sin vínculo, los mixes no vienen de
/// Last.fm aunque el servicio esté activo. Mientras la lista no llega, o si
/// falló, no se afirma nada.
final Provider<bool> showsLastFmMixAttributionProvider =
    Provider.autoDispose<bool>((Ref ref) {
      final RecommendationProvidersResult? result = ref
          .watch(recommendationProvidersProvider)
          .asData
          ?.value;
      if (result is RecommendationProvidersNotSupported) {
        return true;
      }
      final bool isLinked =
          ref.watch(lastFmControllerProvider).linkState ==
          LastFmLinkState.linked;
      return isLinked &&
          isProviderWorking(result, RecommendationProviderId.lastfm);
    });

/// Qué explica la tarjeta de Inicio cuando no hay mixes y no hay Last.fm
/// vinculado.
enum HomeNoMixesKind {
  /// La lista no ha llegado o falló: no se afirma nada.
  none,

  /// Servidor anterior: sólo existe Last.fm, vincularlo es lo que hace falta.
  legacyLinkLastFm,

  /// Algún servicio trabaja: basta con escuchar música.
  listenToMusic,

  /// Ningún servicio trabaja: no se promete nada.
  noServiceWorking,
}

class HomeNoMixesPlan {
  const HomeNoMixesPlan(this.kind, {required this.showsConnect});

  final HomeNoMixesKind kind;

  /// Ofrecer «Connect Last.fm»: sólo si la instancia lo ofrece y está
  /// configurado en el servidor.
  final bool showsConnect;
}

final Provider<HomeNoMixesPlan> homeNoMixesPlanProvider =
    Provider.autoDispose<HomeNoMixesPlan>((Ref ref) {
      final bool isLastFmConfigured =
          ref.watch(lastFmControllerProvider).linkState !=
          LastFmLinkState.notConfigured;
      final RecommendationProvidersResult? result = ref
          .watch(recommendationProvidersProvider)
          .asData
          ?.value;
      return switch (result) {
        // Sin Last.fm configurado un servidor anterior no tiene nada que
        // ofrecer: vincular sería prometer algo imposible.
        RecommendationProvidersNotSupported() when !isLastFmConfigured =>
          const HomeNoMixesPlan(
            HomeNoMixesKind.noServiceWorking,
            showsConnect: false,
          ),
        RecommendationProvidersNotSupported() => const HomeNoMixesPlan(
          HomeNoMixesKind.legacyLinkLastFm,
          showsConnect: true,
        ),
        RecommendationProvidersLoaded() => HomeNoMixesPlan(
          result.providers.any(
                (RecommendationProvider p) => isProviderWorking(result, p.id),
              )
              ? HomeNoMixesKind.listenToMusic
              : HomeNoMixesKind.noServiceWorking,
          showsConnect:
              isLastFmConfigured &&
              (result.byId(RecommendationProviderId.lastfm)?.state ??
                      RecommendationProviderState.unavailable) !=
                  RecommendationProviderState.unavailable,
        ),
        _ => const HomeNoMixesPlan(HomeNoMixesKind.none, showsConnect: false),
      };
    });
