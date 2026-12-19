/// Pie de atribución de un mix de género: la línea de crédito de los datos de
/// ListenBrainz y MusicBrainz, con enlace a ListenBrainz. Sólo se pinta cuando
/// el servidor lista ListenBrainz como activo; sin lista (servidor anterior o
/// fallo) no hay pie.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/theme/app_colors.dart';
import '../../app/theme/app_typography.dart';
import '../../data/api/recommendation_providers_repository.dart';
import '../../state/recommendation_providers_provider.dart';
import '../../ui/strings/app_strings.dart';
import '../recommendations/listenbrainz_screen.dart';

class MixAttributionFooter extends ConsumerWidget {
  const MixAttributionFooter({required this.horizontalPadding, super.key});

  final double horizontalPadding;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final RecommendationProvidersResult? result = ref
        .watch(recommendationProvidersProvider)
        .asData
        ?.value;
    final bool isListenBrainzActive =
        result is RecommendationProvidersLoaded &&
        result.byId(RecommendationProviderId.listenbrainz)?.state ==
            RecommendationProviderState.active;
    if (!isListenBrainzActive) {
      return const SizedBox.shrink();
    }
    return Padding(
      padding: EdgeInsets.symmetric(horizontal: horizontalPadding),
      child: Semantics(
        link: true,
        child: InkWell(
          onTap: () => openExternalLink(context, ref, listenBrainzUrl),
          child: Padding(
            padding: const EdgeInsets.symmetric(vertical: 8),
            child: Text(
              AppStrings.listenBrainzAttribution,
              style: AppTypography.caption.copyWith(
                color: AppColors.textMuted,
                decoration: TextDecoration.underline,
              ),
            ),
          ),
        ),
      ),
    );
  }
}
