import 'package:flutter/material.dart';

import '../app/theme/app_colors.dart';
import '../app/theme/app_spacing.dart';
import '../app/theme/app_typography.dart';
import '../app/theme/melora_shell.dart';
import '../domain/track.dart';
import '../domain/track_list.dart';
import 'artwork_image.dart';
import 'download_bar.dart';
import 'equalizer_bars.dart';
import 'state_chip.dart';
import 'strings/app_strings.dart';

/// Acción protagonista de una fila, según la disponibilidad de la pista.
///
/// Es una elección de presentación (cuál de las acciones ya calculadas por
/// `trackActionsFor` se enseña como botón principal de la fila), no una
/// nueva derivación de estado: `failed` y `needsPick` nunca se mezclan
/// porque cada disponibilidad solo tiene una entrada aquí.
const Map<Availability, TrackAction> _primaryActionByAvailability =
    <Availability, TrackAction>{
      Availability.available: TrackAction.play,
      Availability.downloading: TrackAction.cancelDownload,
      Availability.queued: TrackAction.cancelDownload,
      Availability.matching: TrackAction.cancelDownload,
      Availability.needsPick: TrackAction.choosePick,
      Availability.failed: TrackAction.retryDownload,
      Availability.notAvailable: TrackAction.download,
    };

/// Textos de las acciones que [primaryTrackActionFor] puede devolver.
const Map<TrackAction, String> _primaryActionLabels = <TrackAction, String>{
  TrackAction.play: AppStrings.actionPlay,
  TrackAction.retryDownload: AppStrings.actionRetryDownload,
  TrackAction.choosePick: AppStrings.actionChoosePick,
  TrackAction.cancelDownload: AppStrings.actionCancelDownload,
  TrackAction.download: AppStrings.actionDownload,
};

/// Acción principal a mostrar como botón de [item], compartida por
/// [TrackRow] y `TrackTableRow` para que ambas presentaciones nunca
/// diverjan. Se elige a partir de `item.availability` y se filtra por
/// `item.availableActions`: si esa acción no está entre las calculadas por
/// `trackActionsFor`, no hay botón que mostrar.
TrackAction? primaryTrackActionFor(TrackListItem item) {
  final TrackAction? candidate = _primaryActionByAvailability[item.availability];
  if (candidate == null || !item.availableActions.contains(candidate)) {
    return null;
  }
  return candidate;
}

/// Texto visible de una acción devuelta por [primaryTrackActionFor].
String trackActionLabel(TrackAction action) => _primaryActionLabels[action] ?? '';

/// Fila de pista compacta: la presentación de móvil.
///
/// Carátula de 48 px (o `EqualizerBars` cuando [isNowPlaying]), título,
/// artista con su `StateChip` de punto, barra de descarga cuando hay
/// progreso, y un botón de acción derivado de [primaryTrackActionFor].
///
/// `onLongPress` y el botón `⋯` del menú de acciones (`D-11`) son dos vías
/// de acceso al mismo menú: quien construye la pantalla decide dónde pinta
/// el `⋯`, pero debe cablear ambos al mismo `onLongPress`.
class TrackRow extends StatelessWidget {
  const TrackRow({
    required this.item,
    required this.isNowPlaying,
    this.onTap,
    this.onAction,
    this.onLongPress,
    super.key,
  });

  final TrackListItem item;
  final bool isNowPlaying;
  final VoidCallback? onTap;
  final ValueChanged<TrackAction>? onAction;
  final VoidCallback? onLongPress;

  @override
  Widget build(BuildContext context) {
    final TrackAction? primaryAction = primaryTrackActionFor(item);

    return InkWell(
      onTap: onTap,
      onLongPress: onLongPress,
      borderRadius: BorderRadius.circular(AppSpacing.radiusRowMobile),
      child: Padding(
        padding: const EdgeInsets.symmetric(
          horizontal: AppSpacing.md,
          vertical: AppSpacing.sm,
        ),
        child: Row(
          children: <Widget>[
            _leading(),
            const SizedBox(width: AppSpacing.md),
            Expanded(child: _titleAndState()),
            if (primaryAction != null) ...<Widget>[
              const SizedBox(width: AppSpacing.md),
              _TrackRowActionButton(
                action: primaryAction,
                color: AppColors.colorForAvailability(item.availability),
                onPressed: onAction == null
                    ? null
                    : () => onAction!(primaryAction),
              ),
            ],
          ],
        ),
      ),
    );
  }

  Widget _leading() {
    if (isNowPlaying) {
      return SizedBox(
        width: AppSpacing.trackRowArtworkSize,
        height: AppSpacing.trackRowArtworkSize,
        child: Center(
          child: EqualizerBars(
            isAnimating: item.playbackState == PlaybackState.playing,
            color: AppColors.blue,
          ),
        ),
      );
    }
    return ArtworkImage(
      artworkId: item.artwork.id,
      fallbackSeed: item.artwork.id,
      fallbackText: item.track.title,
      size: AppSpacing.trackRowArtworkSize,
      radius: BorderRadius.circular(AppSpacing.radiusRowMobile),
    );
  }

  Widget _titleAndState() {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      mainAxisSize: MainAxisSize.min,
      children: <Widget>[
        Text(
          item.track.title,
          maxLines: 1,
          overflow: TextOverflow.ellipsis,
          style: AppTypography.rowTitle.copyWith(
            color: isNowPlaying ? AppColors.blue : null,
          ),
        ),
        const SizedBox(height: AppSpacing.xs),
        Row(
          mainAxisSize: MainAxisSize.min,
          children: <Widget>[
            Flexible(
              child: Text(
                item.track.artistName,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: AppTypography.rowSubtitle,
              ),
            ),
            const SizedBox(width: AppSpacing.sm),
            StateChip(availability: item.availability, shell: MeloraShell.mobile),
          ],
        ),
        if (item.downloadProgress != null) ...<Widget>[
          const SizedBox(height: AppSpacing.xs),
          DownloadBar(progress: item.downloadProgress),
        ],
      ],
    );
  }
}

/// Botón de acción compacto de [TrackRow]: una píldora con el texto de la
/// acción, coloreada con el color de estado de la pista.
class _TrackRowActionButton extends StatelessWidget {
  const _TrackRowActionButton({
    required this.action,
    required this.color,
    required this.onPressed,
  });

  final TrackAction action;
  final Color color;
  final VoidCallback? onPressed;

  @override
  Widget build(BuildContext context) {
    return GestureDetector(
      onTap: onPressed,
      child: Container(
        padding: const EdgeInsets.symmetric(
          horizontal: AppSpacing.md,
          vertical: AppSpacing.xs,
        ),
        decoration: BoxDecoration(
          border: Border.all(color: color),
          borderRadius: BorderRadius.circular(AppSpacing.radiusPill),
        ),
        child: Text(
          trackActionLabel(action),
          style: AppTypography.caption.copyWith(color: color),
        ),
      ),
    );
  }
}
