/// Perfil → Recommendations → ListenBrainz: pantalla informativa. Es un
/// servicio del servidor, sin cuenta que vincular; lleva su estado y la
/// atribución de los datos con enlaces a las fuentes y a la licencia.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/layout_resolver.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../data/api/recommendation_providers_repository.dart';
import '../../data/system_browser.dart';
import '../../state/recommendation_providers_provider.dart';
import '../../ui/settings_group.dart';
import '../../ui/strings/app_strings.dart';
import '../profile/sub_page.dart';

const String listenBrainzName = 'ListenBrainz';
const String listenBrainzUrl = 'https://listenbrainz.org';
const String musicBrainzUrl = 'https://musicbrainz.org';
const String attributionLicenseUrl =
    'https://creativecommons.org/licenses/by-nc-sa/3.0/';

/// Texto de estado de un servicio listado; `null` si no se lista.
String? recommendationStateLabel(
  RecommendationProviderState state,
) => switch (state) {
  RecommendationProviderState.active => AppStrings.recommendationsStateActive,
  RecommendationProviderState.paused => AppStrings.recommendationsStatePaused,
  RecommendationProviderState.unavailable => null,
};

class ListenBrainzScreen extends ConsumerWidget {
  const ListenBrainzScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final MeloraShell shell = ref.watch(meloraShellProvider);
    final RecommendationProvidersResult? result = ref
        .watch(recommendationProvidersProvider)
        .asData
        ?.value;
    final String? stateLabel = result is RecommendationProvidersLoaded
        ? _stateLabelOf(result)
        : null;

    return SubPage(
      title: listenBrainzName,
      largeTitle: true,
      lead: AppStrings.listenBrainzIntro,
      children: <Widget>[
        if (stateLabel != null)
          SettingsGroup(
            shell: shell,
            rows: <SettingsRow>[
              SettingsRow.value(
                label: AppStrings.recommendationsStatus,
                value: stateLabel,
              ),
            ],
          ),
        Text(
          AppStrings.listenBrainzAttribution,
          style: AppTypography.caption.copyWith(color: AppColors.textMuted),
        ),
        SettingsGroup(
          shell: shell,
          rows: <SettingsRow>[
            _linkRow(context, ref, listenBrainzName, listenBrainzUrl),
            _linkRow(context, ref, 'MusicBrainz', musicBrainzUrl),
            _linkRow(context, ref, 'CC BY-NC-SA 3.0', attributionLicenseUrl),
          ],
        ),
      ],
    );
  }
}

String? _stateLabelOf(RecommendationProvidersLoaded loaded) {
  final RecommendationProvider? provider = loaded.byId(
    RecommendationProviderId.listenbrainz,
  );
  return provider == null ? null : recommendationStateLabel(provider.state);
}

SettingsRow _linkRow(
  BuildContext context,
  WidgetRef ref,
  String label,
  String url,
) {
  return SettingsRow.navigable(
    label: label,
    value: Uri.parse(url).host,
    onTap: () => openExternalLink(context, ref, url),
  );
}

/// Únicos sitios a los que esta pantalla lleva al usuario.
const Set<String> allowedExternalHosts = <String>{
  'listenbrainz.org',
  'musicbrainz.org',
  'creativecommons.org',
};

/// Si [url] es `https` y su host es exactamente uno de los permitidos.
bool isAllowedExternalUrl(String url) {
  final Uri? uri = Uri.tryParse(url);
  return uri != null &&
      uri.scheme == 'https' &&
      allowedExternalHosts.contains(uri.host);
}

/// Abre [url] en el navegador del sistema; si no se puede, lo dice. Una URL
/// fuera de la lista permitida no se abre.
Future<void> openExternalLink(
  BuildContext context,
  WidgetRef ref,
  String url,
) async {
  final ScaffoldMessengerState messenger = ScaffoldMessenger.of(context);
  final bool isOpened =
      isAllowedExternalUrl(url) &&
      await ref.read(systemBrowserLauncherProvider)(Uri.parse(url));
  if (!isOpened) {
    messenger
      ..hideCurrentSnackBar()
      ..showSnackBar(
        SnackBar(content: Text(AppStrings.listenBrainzLinkNotOpened)),
      );
  }
}
