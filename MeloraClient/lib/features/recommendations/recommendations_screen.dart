/// Perfil → Recommendations: los servicios de recomendación que ofrece el
/// servidor. La lista sale de `/me/recommendation-providers`; con un servidor
/// anterior, sin esa ruta, sólo se lista Last.fm si está configurado. Al
/// pulsar una fila se abre la pantalla propia del servicio.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/layout_resolver.dart';
import '../../app/routing/routes.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../domain/lastfm.dart';
import '../../data/api/recommendation_providers_repository.dart';
import '../../state/lastfm_controller.dart';
import '../../state/recommendation_providers_provider.dart';
import '../../ui/settings_group.dart';
import '../../ui/strings/app_strings.dart';
import '../profile/sub_page.dart';
import 'listenbrainz_screen.dart';

class RecommendationsScreen extends ConsumerWidget {
  const RecommendationsScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final MeloraShell shell = ref.watch(meloraShellProvider);
    final LastFmStatus lastFm = ref.watch(lastFmControllerProvider);
    // `unknown` es «aún no leído»: el servicio se lista sin estado en vez de
    // enseñar un vacío que parecería un fallo.
    // Sólo un servidor anterior, sin la lista, deja que `/me/lastfm` decida si
    // se lista Last.fm; con la lista en espera o fallida sólo cuenta un vínculo
    // que ya existe.
    final AsyncValue<RecommendationProvidersResult> async = ref.watch(
      recommendationProvidersProvider,
    );
    final RecommendationProvidersResult? providers = async.value;
    final RecommendationProvidersLoaded? loaded =
        providers is RecommendationProvidersLoaded ? providers : null;
    // Durante una recarga el valor anterior puede conservarse o no: la espera
    // se lee del estado de carga, no de que falte el valor.
    final bool isWaiting = async.isLoading;
    final bool hasFailed =
        providers is RecommendationProvidersUnavailable || async.hasError;
    // Un vínculo existente sigue listado aunque la instancia ya no ofrezca
    // Last.fm: es la única vía para verlo y desvincularlo.
    final bool hasLastFmLink = switch (lastFm.linkState) {
      LastFmLinkState.linked ||
      LastFmLinkState.pending ||
      LastFmLinkState.authError => true,
      _ => false,
    };
    final bool isLastFmListed = switch (providers) {
      RecommendationProvidersNotSupported() =>
        lastFm.linkState != LastFmLinkState.notConfigured,
      RecommendationProvidersLoaded() =>
        providers.byId(RecommendationProviderId.lastfm) != null ||
            hasLastFmLink,
      _ => hasLastFmLink,
    };
    final RecommendationProvider? listenBrainz = loaded?.byId(
      RecommendationProviderId.listenbrainz,
    );
    final String? listenBrainzState = listenBrainz == null
        ? null
        : recommendationStateLabel(listenBrainz.state);

    void open(String route) =>
        shell == MeloraShell.desktop ? context.go(route) : context.push(route);

    final List<SettingsRow> rows = <SettingsRow>[
      if (isLastFmListed)
        SettingsRow.navigable(
          label: AppStrings.lastFmTitle,
          value: _lastFmValue(lastFm),
          onTap: () => open(Routes.settingsLinkedAccountsLastFm),
        ),
      if (listenBrainzState != null)
        SettingsRow.navigable(
          label: listenBrainzName,
          value: listenBrainzState,
          onTap: () => open(Routes.settingsRecommendationsListenBrainz),
        ),
    ];

    return SubPage(
      title: AppStrings.recommendationsTitle,
      largeTitle: true,
      lead: AppStrings.recommendationsSub,
      children: <Widget>[
        if (rows.isNotEmpty) SettingsGroup(shell: shell, rows: rows),
        if (hasFailed)
          Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                Semantics(
                  liveRegion: true,
                  child: Text(
                    AppStrings.homeLoadError,
                    style: AppTypography.body,
                  ),
                ),
                Align(
                  alignment: Alignment.centerLeft,
                  child: isWaiting
                      ? Padding(
                          padding: const EdgeInsets.all(12),
                          child: SizedBox(
                            width: 20,
                            height: 20,
                            child: CircularProgressIndicator(
                              strokeWidth: 2,
                              semanticsLabel: AppStrings.privacyUseHistoryLoading,
                            ),
                          ),
                        )
                      : TextButton(
                          onPressed: () =>
                              ref.invalidate(recommendationProvidersProvider),
                          child: Text(AppStrings.retry),
                        ),
                ),
              ],
            )
        else if (providers == null)
          const Padding(
            padding: EdgeInsets.symmetric(vertical: 16),
            child: Center(child: CircularProgressIndicator()),
          )
        else if (rows.isEmpty)
          Text(AppStrings.recommendationsEmpty, style: AppTypography.body),
      ],
    );
  }
}

String? _lastFmValue(LastFmStatus status) {
  if (status.instance?.proRequired ?? false) {
    return AppStrings.recommendationsPausedPro;
  }
  return switch (status.linkState) {
    LastFmLinkState.linked => AppStrings.profileLastFmConnected,
    LastFmLinkState.notLinked => AppStrings.profileLastFmNotConnected,
    _ => null,
  };
}
