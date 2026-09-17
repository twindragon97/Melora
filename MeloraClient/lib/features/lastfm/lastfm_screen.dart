/// Ajustes → Linked accounts → Last.fm (`m0-client-architecture.md` §9.1 #24,
/// bloque B7c).
///
/// `D-42`: la vinculación la gestiona **MeloraServer**. El secreto de
/// aplicación nunca llega al cliente y la sesión personal se guarda cifrada en
/// el servidor. Esta pantalla solo inicia el flujo y refleja el estado.
///
/// `D-15`: al vincular y al desvincular, el estado dependiente se invalida y
/// las pantallas afectadas se refrescan **sin reiniciar la app**. Eso ya lo
/// hace `LastFmController`; aquí se puede comprobar volviendo a Home.
///
/// `D-50`: la atribución de Last.fm es obligatoria donde se muestran sus datos.
/// El texto exacto está marcado como **provisional** en el mock: lo tiene que
/// verificar `integration-researcher` contra la documentación oficial antes de
/// M21. **No se inventa una frase legal.**
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/theme/app_colors.dart';
import '../../app/theme/app_spacing.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../domain/lastfm.dart';
import '../../mock/mock_lastfm.dart' as mock_lastfm;
import '../../state/lastfm_controller.dart';
import '../../ui/artwork_image.dart';
import '../../ui/destructive_button.dart';
import '../../ui/primary_button.dart';
import '../../ui/section_header.dart';
import '../../ui/strings/app_strings.dart';

class LastFmScreen extends ConsumerWidget {
  const LastFmScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final LastFmStatus status = ref.watch(lastFmControllerProvider);
    final LastFmController controller = ref.read(
      lastFmControllerProvider.notifier,
    );
    final bool isLinked = status.linkState == LastFmLinkState.linked;

    return Scaffold(
      appBar: AppBar(title: const Text(AppStrings.lastFmTitle)),
      body: SafeArea(
        child: ListView(
          padding: const EdgeInsets.all(AppSpacing.lg),
          children: <Widget>[
            _StatusCard(status: status),
            const SizedBox(height: AppSpacing.xl),
            if (!isLinked)
              PrimaryButton(
                label: AppStrings.lastFmLink,
                shell: MeloraShell.mobile,
                isLoading: status.linkState == LastFmLinkState.linking,
                onPressed: status.linkState == LastFmLinkState.linking
                    ? null
                    : () {
                        controller.startLinking();
                        // En M0 no se abre el navegador: la vinculación se
                        // completa localmente para poder ver el estado
                        // resultante y el refresco reactivo de `D-15`.
                        controller.completeLinking(
                          AppStrings.lastFmDemoUsername,
                        );
                      },
              )
            else
              DestructiveButton(
                label: AppStrings.lastFmUnlink,
                shell: MeloraShell.mobile,
                onPressed: () => _confirmUnlink(context, controller),
              ),
            if (isLinked) ...<Widget>[
              const SizedBox(height: AppSpacing.xl),
              const SectionHeader(title: AppStrings.lastFmRecentlyScrobbled),
              const SizedBox(height: AppSpacing.sm),
              for (final Scrobble scrobble in mock_lastfm.recentlyScrobbled)
                ListTile(
                  contentPadding: EdgeInsets.zero,
                  leading: ArtworkImage(
                    artworkId: scrobble.artworkId,
                    fallbackSeed: scrobble.trackTitle,
                    fallbackText: scrobble.trackTitle,
                    size: AppSpacing.trackRowArtworkSize,
                  ),
                  title: Text(
                    scrobble.trackTitle,
                    style: AppTypography.rowTitle,
                  ),
                  subtitle: Text(
                    scrobble.artistName,
                    style: AppTypography.rowSubtitle,
                  ),
                ),
            ],
            const SizedBox(height: AppSpacing.xl),
            _Attribution(text: status.attributionText),
          ],
        ),
      ),
    );
  }

  void _confirmUnlink(BuildContext context, LastFmController controller) {
    showDialog<void>(
      context: context,
      builder: (BuildContext dialogContext) => AlertDialog(
        title: const Text(AppStrings.lastFmUnlinkConfirmTitle),
        content: const Text(AppStrings.lastFmUnlinkConfirmBody),
        actions: <Widget>[
          TextButton(
            onPressed: () => Navigator.of(dialogContext).pop(),
            child: const Text(AppStrings.cancel),
          ),
          TextButton(
            onPressed: () {
              Navigator.of(dialogContext).pop();
              controller.unlink();
            },
            child: const Text(AppStrings.lastFmUnlink),
          ),
        ],
      ),
    );
  }
}

class _StatusCard extends StatelessWidget {
  const _StatusCard({required this.status});

  final LastFmStatus status;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.all(AppSpacing.lg),
      decoration: BoxDecoration(
        color: AppColors.surface,
        borderRadius: BorderRadius.circular(AppSpacing.radiusCardMobileSmall),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Text(_label(status), style: AppTypography.sectionTitle),
          if (status.username != null) ...<Widget>[
            const SizedBox(height: AppSpacing.xs),
            Text(status.username!, style: AppTypography.rowSubtitle),
          ],
          if (status.errorMessage != null) ...<Widget>[
            const SizedBox(height: AppSpacing.sm),
            Text(
              status.errorMessage!,
              style: AppTypography.caption.copyWith(color: AppColors.error),
            ),
          ],
          const SizedBox(height: AppSpacing.md),
          const Text(AppStrings.lastFmBenefits, style: AppTypography.body),
        ],
      ),
    );
  }

  /// El estado visible combina vinculación y readiness: "vinculado pero sin
  /// datos suficientes" es un estado propio (`D-49`), no un caso de "vinculado".
  String _label(LastFmStatus status) {
    switch (status.linkState) {
      case LastFmLinkState.notLinked:
        return AppStrings.lastFmNotLinked;
      case LastFmLinkState.linking:
        return AppStrings.lastFmLinking;
      case LastFmLinkState.error:
        return AppStrings.lastFmError;
      case LastFmLinkState.linked:
        return status.readiness == PersonalizationReadiness.ready
            ? AppStrings.lastFmLinked
            : AppStrings.lastFmWarmingUp;
    }
  }
}

/// `D-50` y `D-65`: la atribución es obligatoria y **provisional** hasta que se
/// verifique el texto oficial. Si no hay texto, no se inventa uno.
class _Attribution extends StatelessWidget {
  const _Attribution({required this.text});

  final String? text;

  @override
  Widget build(BuildContext context) {
    final String? value = text;
    if (value == null) {
      return const SizedBox.shrink();
    }
    return Text(value, style: AppTypography.caption);
  }
}
