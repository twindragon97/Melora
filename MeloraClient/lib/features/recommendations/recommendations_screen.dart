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
    // Mientras la lista del servidor no llega, o si el servidor es anterior y
    // no la tiene, manda lo que dice `/me/lastfm`, como antes.
    final RecommendationProvidersResult? providers = ref
        .watch(recommendationProvidersProvider)
        .asData
        ?.value;
    final RecommendationProvidersLoaded? loaded =
        providers is RecommendationProvidersLoaded ? providers : null;
    final bool isLoading = providers == null;
    final bool hasFailed = providers is RecommendationProvidersUnavailable;
    // Un vínculo existente sigue listado aunque la instancia ya no ofrezca
    // Last.fm: es la única vía para verlo y desvincularlo.
    final bool hasLastFmLink = switch (lastFm.linkState) {
      LastFmLinkState.linked ||
      LastFmLinkState.pending ||
      LastFmLinkState.authError => true,
      _ => false,
    };
    final bool isLastFmListed = hasFailed
        ? false
        : loaded == null
        ? lastFm.linkState != LastFmLinkState.notConfigured
        : loaded.byId(RecommendationProviderId.lastfm) != null || hasLastFmLink;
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
        if (rows.isNotEmpty)
          SettingsGroup(shell: shell, rows: rows)
        else if (hasFailed) ...<Widget>[
          Text(AppStrings.homeLoadError, style: AppTypography.body),
          Align(
            alignment: Alignment.centerLeft,
            child: TextButton(
              onPressed: () => ref.invalidate(recommendationProvidersProvider),
              child: Text(AppStrings.retry),
            ),
          ),
        ] else if (!isLoading)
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
