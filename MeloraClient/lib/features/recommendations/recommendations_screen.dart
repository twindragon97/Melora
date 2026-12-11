/// Perfil → Recommendations: los servicios de recomendación configurados en el
/// servidor. Hoy sólo existe Last.fm, y aparece únicamente si el servidor lo
/// tiene configurado; al pulsar una fila se abre la pantalla propia del
/// servicio.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/layout_resolver.dart';
import '../../app/routing/routes.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../domain/lastfm.dart';
import '../../state/lastfm_controller.dart';
import '../../ui/settings_group.dart';
import '../../ui/strings/app_strings.dart';
import '../profile/sub_page.dart';

class RecommendationsScreen extends ConsumerWidget {
  const RecommendationsScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final MeloraShell shell = ref.watch(meloraShellProvider);
    final LastFmStatus lastFm = ref.watch(lastFmControllerProvider);
    // `unknown` es «aún no leído»: el servicio se lista sin estado en vez de
    // enseñar un vacío que parecería un fallo.
    final bool isLastFmConfigured =
        lastFm.linkState != LastFmLinkState.notConfigured;

    return SubPage(
      title: AppStrings.recommendationsTitle,
      largeTitle: true,
      lead: AppStrings.recommendationsSub,
      children: <Widget>[
        if (isLastFmConfigured)
          SettingsGroup(
            shell: shell,
            rows: <SettingsRow>[
              SettingsRow.navigable(
                label: AppStrings.lastFmTitle,
                value: _lastFmValue(lastFm),
                onTap: () => shell == MeloraShell.desktop
                    ? context.go(Routes.settingsLinkedAccountsLastFm)
                    : context.push(Routes.settingsLinkedAccountsLastFm),
              ),
            ],
          )
        else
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
