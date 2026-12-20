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

/// Si un mix (su página o la fila de Inicio) lleva «Powered by Last.fm».
/// El grafo de recomendación es de la instancia: con Last.fm activo sus datos
/// entran en los mixes de todas las cuentas, estén vinculadas o no, y la
/// atribución les corresponde a todas. En pausa ya no se leen datos nuevos,
/// pero los mixes publicados antes pueden llevarlos: sólo lo muestran las
/// cuentas que tienen o tuvieron vínculo. Un servidor anterior sólo conoce
/// Last.fm. Si la lista falló, se mantiene el crédito a la cuenta vinculada
/// por prudencia; mientras carga, no se afirma nada.
final Provider<bool> showsLastFmMixAttributionProvider =
    Provider.autoDispose<bool>((Ref ref) {
      final AsyncValue<RecommendationProvidersResult> async = ref.watch(
        recommendationProvidersProvider,
      );
      final LastFmLinkState linkState = ref
          .watch(lastFmControllerProvider)
          .linkState;
      final RecommendationProvidersResult? result = async.asData?.value;
      if (result == null) {
        // Cargando: nada. Fallida: reserva conservadora sólo si hay vínculo.
        return async.hasError && linkState == LastFmLinkState.linked;
      }
      return switch (result) {
        RecommendationProvidersNotSupported() => true,
        RecommendationProvidersUnavailable() =>
          linkState == LastFmLinkState.linked,
        RecommendationProvidersLoaded() =>
          switch (result.byId(RecommendationProviderId.lastfm)?.state) {
            RecommendationProviderState.active => true,
            RecommendationProviderState.paused =>
              linkState == LastFmLinkState.linked ||
                  linkState == LastFmLinkState.authError ||
                  linkState == LastFmLinkState.pending,
            _ => false,
          },
      };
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
          // Un servicio en pausa no genera mixes nuevos: sólo uno activo
          // justifica decir «escucha música».
          result.providers.any(
                (RecommendationProvider p) =>
                    p.state == RecommendationProviderState.active,
              )
              ? HomeNoMixesKind.listenToMusic
              : HomeNoMixesKind.noServiceWorking,
          // Vincular sólo da mixes si Last.fm trabaja: en pausa (sin Pro en
          // la clave del servidor) no los daría.
          showsConnect:
              isLastFmConfigured &&
              result.byId(RecommendationProviderId.lastfm)?.state ==
                  RecommendationProviderState.active,
        ),
        _ => const HomeNoMixesPlan(HomeNoMixesKind.none, showsConnect: false),
      };
    });

/// Qué tarjeta pinta Inicio con Last.fm vinculado y sin mixes publicados.
enum HomeLinkedNoMixesNotice {
  /// La lista de servicios aún carga: no se afirma nada.
  none,

  /// Last.fm está en pausa por falta de Pro y nadie más genera mixes.
  proRequired,

  /// Los mixes están en camino: basta con esperar o escuchar música.
  warming,
}

/// Con Last.fm vinculado y sin mixes publicados, qué explica Inicio. No dice
/// «en pausa» si otro servicio activo está generando mixes: entonces llegarán
/// y basta con esperar. Mientras la lista carga no se pinta ninguna tarjeta,
/// para que una espera no parezca un fallo.
final Provider<HomeLinkedNoMixesNotice> homeLinkedNoMixesNoticeProvider =
    Provider.autoDispose<HomeLinkedNoMixesNotice>((Ref ref) {
      final bool isProRequired =
          ref.watch(lastFmControllerProvider).instance?.proRequired ?? false;
      if (!isProRequired) {
        return HomeLinkedNoMixesNotice.warming;
      }
      final AsyncValue<RecommendationProvidersResult> async = ref.watch(
        recommendationProvidersProvider,
      );
      if (!async.hasValue && !async.hasError) {
        return HomeLinkedNoMixesNotice.none;
      }
      final RecommendationProvidersResult? result = async.asData?.value;
      if (result is! RecommendationProvidersLoaded) {
        return HomeLinkedNoMixesNotice.proRequired;
      }
      final bool isAnotherServiceActive = result.providers.any(
        (RecommendationProvider p) =>
            p.id != RecommendationProviderId.lastfm &&
            p.state == RecommendationProviderState.active,
      );
      return isAnotherServiceActive
          ? HomeLinkedNoMixesNotice.warming
          : HomeLinkedNoMixesNotice.proRequired;
    });
