import 'package:flutter/gestures.dart';
import 'package:flutter/material.dart';

import '../app/theme/app_colors.dart';
import '../app/theme/app_spacing.dart';
import '../app/theme/app_typography.dart';
import '../app/theme/melora_shell.dart';
import '../domain/track.dart';
import '../domain/track_list.dart';
import 'equalizer_bars.dart';
import 'state_chip.dart';
import 'strings/app_strings.dart';
import 'track_row.dart' show primaryTrackActionFor, trackActionLabel;

/// Fila de pista tabular: la presentación de desktop.
///
/// No es la fila de móvil estirada: es una fila de tabla con columnas
/// alineadas (`#`, título + artista, álbum, estado, duración, acción, ♥ y,
/// solo si se pasa [onCancel], ✕), con estado `hover` visible como el resto
/// de los elementos interactivos de desktop.
class TrackTableRow extends StatefulWidget {
  const TrackTableRow({
    required this.index,
    required this.item,
    required this.isNowPlaying,
    this.onTap,
    this.onAction,
    this.onSecondaryTap,
    this.onCancel,
    super.key,
  });

  final int index;
  final TrackListItem item;
  final bool isNowPlaying;
  final VoidCallback? onTap;

  /// Cubre tanto la acción protagonista de la fila como `like`/`unlike` del
  /// corazón.
  final ValueChanged<TrackAction>? onAction;

  /// Menú contextual con clic derecho (`D-11`).
  final VoidCallback? onSecondaryTap;

  /// `null` oculta la columna ✕: solo la pantalla de descargas la pasa.
  final VoidCallback? onCancel;

  @override
  State<TrackTableRow> createState() => _TrackTableRowState();
}

class _TrackTableRowState extends State<TrackTableRow> {
  bool _isHovered = false;

  @override
  Widget build(BuildContext context) {
    final TrackListItem item = widget.item;
    final TrackAction? primaryAction = primaryTrackActionFor(item);
    final bool isLiked = item.track.isLiked;

    return MouseRegion(
      onEnter: (PointerEnterEvent event) => setState(() => _isHovered = true),
      onExit: (PointerExitEvent event) => setState(() => _isHovered = false),
      child: GestureDetector(
        onTap: widget.onTap,
        onSecondaryTap: widget.onSecondaryTap,
        child: Container(
          color: _isHovered ? AppColors.surfaceRaised : null,
          padding: const EdgeInsets.symmetric(
            horizontal: AppSpacing.md,
            vertical: AppSpacing.sm,
          ),
          child: Row(
            children: <Widget>[
              SizedBox(
                width: AppSpacing.trackTableIndexColumnWidth,
                child: _indexOrEqualizer(item),
              ),
              const SizedBox(width: AppSpacing.md),
              Expanded(flex: 3, child: _titleAndArtist(item)),
              const SizedBox(width: AppSpacing.md),
              Expanded(
                child: Text(
                  item.track.albumName,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: AppTypography.rowSubtitle,
                ),
              ),
              const SizedBox(width: AppSpacing.md),
              Expanded(
                child: StateChip(
                  availability: item.availability,
                  shell: MeloraShell.desktop,
                ),
              ),
              const SizedBox(width: AppSpacing.md),
              SizedBox(
                width: AppSpacing.trackTableDurationColumnWidth,
                child: Text(
                  AppStrings.trackDurationLabel(item.duration),
                  style: AppTypography.rowSubtitle,
                ),
              ),
              SizedBox(
                width: AppSpacing.trackTableActionColumnWidth,
                child: _actionCell(primaryAction),
              ),
              SizedBox(
                width: AppSpacing.trackTableIconColumnWidth,
                child: _heartCell(isLiked),
              ),
              if (widget.onCancel != null)
                SizedBox(
                  width: AppSpacing.trackTableIconColumnWidth,
                  child: _cancelCell(),
                ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _indexOrEqualizer(TrackListItem item) {
    if (widget.isNowPlaying) {
      return EqualizerBars(
        isAnimating: item.playbackState == PlaybackState.playing,
      );
    }
    return Text('${widget.index}', style: AppTypography.rowSubtitle);
  }

  Widget _titleAndArtist(TrackListItem item) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      mainAxisSize: MainAxisSize.min,
      children: <Widget>[
        Text(
          item.track.title,
          maxLines: 1,
          overflow: TextOverflow.ellipsis,
          style: AppTypography.rowTitle.copyWith(
            color: widget.isNowPlaying ? AppColors.blue : null,
          ),
        ),
        Text(
          item.track.artistName,
          maxLines: 1,
          overflow: TextOverflow.ellipsis,
          style: AppTypography.rowSubtitle,
        ),
      ],
    );
  }

  Widget _actionCell(TrackAction? action) {
    if (action == null) {
      return const SizedBox.shrink();
    }
    return IconButton(
      onPressed: widget.onAction == null
          ? null
          : () => widget.onAction!(action),
      tooltip: trackActionLabel(action),
      color: AppColors.colorForAvailability(widget.item.availability),
      icon: Icon(_iconForAction(action)),
    );
  }

  Widget _heartCell(bool isLiked) {
    final TrackAction likeAction = isLiked
        ? TrackAction.unlike
        : TrackAction.like;
    return IconButton(
      onPressed: widget.onAction == null
          ? null
          : () => widget.onAction!(likeAction),
      tooltip: isLiked ? AppStrings.actionUnlike : AppStrings.actionLike,
      color: isLiked ? AppColors.pink : AppColors.textMuted,
      icon: Icon(isLiked ? Icons.favorite : Icons.favorite_border),
    );
  }

  Widget _cancelCell() {
    return IconButton(
      onPressed: widget.onCancel,
      tooltip: AppStrings.downloadsCancelRequest,
      color: AppColors.textMuted,
      icon: const Icon(Icons.close),
    );
  }

  IconData _iconForAction(TrackAction action) {
    switch (action) {
      case TrackAction.play:
        return Icons.play_arrow;
      case TrackAction.retryDownload:
        return Icons.refresh;
      case TrackAction.choosePick:
        return Icons.tune;
      case TrackAction.cancelDownload:
        // Deliberadamente distinto de `Icons.close`: ese glifo está
        // reservado a la columna ✕ de `onCancel` (cancelación de la
        // solicitud de descarga en la pantalla de descargas), que es una
        // función aparte de esta acción por fila (`D-82`).
        return Icons.cancel_outlined;
      case TrackAction.download:
        return Icons.download;
      case TrackAction.playNext:
      case TrackAction.addToQueue:
      case TrackAction.addToPlaylist:
      case TrackAction.like:
      case TrackAction.unlike:
      case TrackAction.goToAlbum:
      case TrackAction.goToArtist:
      case TrackAction.reprioritise:
        return Icons.more_horiz;
    }
  }
}
