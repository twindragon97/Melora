/// Ajustes → Linked accounts → Last.fm, copiada del prototipo (M:L655-682):
/// tarjeta con degradado rosa-azul, título, explicación, tres ventajas con su
/// marca, el botón de conectar o desconectar y, vinculada, los scrobbles
/// recientes.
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
/// El texto exacto está pendiente de verificar contra la documentación oficial
/// antes de M21. **No se inventa una frase legal**: sin texto, no se pinta.
///
/// Las ventajas son las de `D-14`: sin Last.fm no hay mixes ni
/// recomendaciones. "Loved tracks in sync", del prototipo, no está decidido y
/// no se promete.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/theme/app_colors.dart';
import '../../app/theme/app_gradients.dart';
import '../../app/theme/app_typography.dart';
import '../../domain/lastfm.dart';
import '../../mock/mock_clock.dart';
import '../../mock/mock_lastfm.dart' as mock_lastfm;
import '../../state/catalog_controller.dart';
import '../../state/lastfm_controller.dart';
import '../../state/toast_controller.dart';
import '../../ui/artwork_image.dart';
import '../../ui/melora_sheet.dart';
import '../../ui/strings/app_strings.dart';
import '../profile/sub_page.dart';

class LastFmScreen extends ConsumerWidget {
  const LastFmScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final LastFmStatus status = ref.watch(lastFmControllerProvider);
    final bool isLinked = status.linkState == LastFmLinkState.linked;

    return SubPage(
      title: AppStrings.lastFmTitle,
      largeTitle: true,
      children: <Widget>[
        _LinkCard(status: status),
        if (isLinked)
          Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              Text(
                AppStrings.lastFmRecentlyScrobbled.toUpperCase(),
                style: AppTypography.stateOverline.copyWith(
                  letterSpacing: 1.1,
                  color: AppColors.textFaint,
                ),
              ),
              const SizedBox(height: 10),
              for (final Scrobble scrobble in mock_lastfm.recentlyScrobbled)
                _ScrobbleRow(scrobble: scrobble),
            ],
          ),
        if (status.attributionText != null)
          Text(status.attributionText!, style: AppTypography.caption),
      ],
    );
  }
}

class _LinkCard extends ConsumerWidget {
  const _LinkCard({required this.status});

  final LastFmStatus status;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final LastFmController controller = ref.read(
      lastFmControllerProvider.notifier,
    );
    final bool isLinked = status.linkState == LastFmLinkState.linked;
    final bool isLinking = status.linkState == LastFmLinkState.pending;

    return Container(
      padding: const EdgeInsets.all(20),
      decoration: BoxDecoration(
        gradient: AppGradients.lastFmCard,
        borderRadius: BorderRadius.circular(22),
        border: Border.all(color: const Color(0x14FFFFFF)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: <Widget>[
          Text(
            _title(),
            style: AppTypography.subTitle.copyWith(
              fontSize: 20,
              height: 1.25,
              letterSpacing: -0.6,
            ),
          ),
          const SizedBox(height: 13),
          Text(
            _subtitle(),
            style: AppTypography.body.copyWith(color: AppColors.textSecondary),
          ),
          const SizedBox(height: 13),
          for (final String perk in const <String>[
            AppStrings.lastFmPerkScrobbling,
            AppStrings.lastFmPerkRecommendations,
            AppStrings.lastFmPerkMixes,
          ])
            Padding(
              padding: const EdgeInsets.only(bottom: 9),
              child: _Perk(label: perk, isOn: isLinked),
            ),
          const SizedBox(height: 4),
          if (isLinked)
            SubPageAction(
              label: AppStrings.lastFmUnlink,
              style: SubPageActionStyle.destructive,
              onPressed: () => _confirmUnlink(context, ref),
            )
          else
            Opacity(
              opacity: isLinking ? 0.6 : 1,
              child: SubPageAction(
                label: isLinking
                    ? AppStrings.lastFmLinking
                    : AppStrings.homeLinkLastFmButton,
                cyan: true,
                onPressed: () {
                  if (isLinking) {
                    return;
                  }
                  controller.startLinking();
                  // En M0 no se abre el navegador: la vinculación se completa
                  // localmente para poder ver el estado resultante y el
                  // refresco reactivo de `D-15`.
                  controller.completeLinking(AppStrings.lastFmDemoUsername);
                  ref
                      .read(toastControllerProvider.notifier)
                      .show(AppStrings.lastFmConnectedToast);
                },
              ),
            ),
        ],
      ),
    );
  }

  /// El estado visible combina vinculación y readiness: "vinculado pero sin
  /// datos suficientes" es un estado propio (`D-49`), no un caso de "vinculado".
  String _title() => switch (status.linkState) {
    LastFmLinkState.notConfigured ||
    LastFmLinkState.unknown ||
    LastFmLinkState.notLinked => AppStrings.lastFmConnectTitle,
    LastFmLinkState.pending => AppStrings.lastFmLinking,
    LastFmLinkState.authError => AppStrings.lastFmError,
    LastFmLinkState.linked => AppStrings.lastFmConnectedAs(
      status.username ?? '',
    ),
  };

  String _subtitle() => switch (status.linkState) {
    LastFmLinkState.notConfigured ||
    LastFmLinkState.unknown ||
    LastFmLinkState.notLinked ||
    LastFmLinkState.pending => AppStrings.lastFmConnectSub,
    LastFmLinkState.authError => status.errorMessage ?? AppStrings.lastFmConnectSub,
    LastFmLinkState.linked =>
      status.readiness == PersonalizationReadiness.ready
          ? AppStrings.lastFmConnectedSub
          : AppStrings.lastFmWarmingSub,
  };

  void _confirmUnlink(BuildContext context, WidgetRef ref) {
    showMeloraSheet<void>(
      context: context,
      title: AppStrings.lastFmUnlinkConfirmTitle,
      subtitle: AppStrings.lastFmUnlinkConfirmBody,
      children: <Widget>[
        SheetRow(
          title: AppStrings.lastFmUnlink,
          destructive: true,
          onTap: () {
            closeMeloraSheet(context);
            ref.read(lastFmControllerProvider.notifier).unlink();
            ref
                .read(toastControllerProvider.notifier)
                .show(AppStrings.lastFmDisconnectedToast);
          },
        ),
      ],
    );
  }
}

/// Ventaja con su marca de 17 px: verde cuando está vinculada, gris cuando no
/// (M:L665-669).
class _Perk extends StatelessWidget {
  const _Perk({required this.label, required this.isOn});

  final String label;
  final bool isOn;

  @override
  Widget build(BuildContext context) {
    return Row(
      children: <Widget>[
        Container(
          width: 17,
          height: 17,
          decoration: BoxDecoration(
            shape: BoxShape.circle,
            color: isOn
                ? AppColors.success.withValues(alpha: 0.9)
                : const Color(0x24FFFFFF),
          ),
          child: const Icon(Icons.check_rounded, size: 11, color: Colors.white),
        ),
        const SizedBox(width: 10),
        Expanded(
          child: Text(
            label,
            style: AppTypography.chip.copyWith(
              fontSize: 13,
              color: isOn ? AppColors.success : AppColors.textMuted,
            ),
          ),
        ),
      ],
    );
  }
}

/// Scrobble reciente con la anatomía de una fila de pista.
class _ScrobbleRow extends ConsumerWidget {
  const _ScrobbleRow({required this.scrobble});

  final Scrobble scrobble;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 7),
      child: Row(
        children: <Widget>[
          ArtworkImage(
            artwork: ref
                .read(catalogControllerProvider.notifier)
                .artworkOf(scrobble.artworkId),
            artworkId: scrobble.artworkId,
            fallbackText: scrobble.trackTitle,
            gloss: CoverGloss.row,
          ),
          const SizedBox(width: 13),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                Text(
                  scrobble.trackTitle,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: AppTypography.rowTitle,
                ),
                const SizedBox(height: 3),
                Text(
                  AppStrings.lastFmScrobbleSub(
                    scrobble.artistName,
                    MockClock.now.difference(scrobble.scrobbledAt),
                  ),
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: AppTypography.rowSubtitle,
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}
