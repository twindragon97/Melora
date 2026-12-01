import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../app/theme/app_colors.dart';
import '../app/theme/app_gradients.dart';
import '../app/theme/app_typography.dart';
import '../app/theme/melora_shell.dart';
import '../domain/track.dart';
import '../domain/track_list.dart';
import '../state/library_saves_controller.dart';
import 'artwork_image.dart';
import 'download_progress_bar.dart';
import 'hoverable.dart';
import 'state_chip.dart';
import 'strings/app_strings.dart';
import 'track_row.dart'
    show primaryTrackActionFor, shouldShowDisabledDownloadScaffold;

/// Columnas de la fila de pista de escritorio.
///
/// - [full]: la tabla del detalle (D:L444-452): `#`, título, álbum, estado,
///   duración y acción.
/// - [compact]: "Quick picks" de Home (D:L151): sin álbum y más estrecha.
enum TrackTableLayout { full, compact }

/// Ancho de la columna de acción. El prototipo le da 44 px (34 en la
/// compacta) y la píldora "Download" se sale por encima de la duración; aquí
/// se ensancha para que "Download", "Try again" y "Choose" quepan sin tapar
/// nada.
double trackTableActionWidth(TrackTableLayout layout) =>
    layout == TrackTableLayout.compact ? 88 : 96;

/// Por debajo de este ancho la tabla completa quita la columna de álbum para
/// que el título no se quede sin sitio (ventanas estrechas).
const double trackTableAlbumMinWidth = 760;

/// Si la tabla de [layout] enseña la columna de álbum con [width] disponible.
bool trackTableShowsAlbum(TrackTableLayout layout, double width) =>
    layout == TrackTableLayout.full && width >= trackTableAlbumMinWidth;

/// Fila de pista de escritorio, copiada del prototipo (D:L448-501).
///
/// No es la fila de móvil estirada: es una fila de tabla con columnas
/// alineadas bajo [TrackTableHeader] y estado de hover.
///
/// La columna de estado enseña la barra de progreso mientras descarga y un
/// chip en el resto de estados; lo que ya está en el servidor no lleva
/// etiqueta. La última columna es la acción que necesita la pista
/// ("Download", "Try again", "Choose") o, si no necesita ninguna, el corazón.
/// El clic derecho abre el menú de acciones (`D-11`).
class TrackTableRow extends StatelessWidget {
  const TrackTableRow({
    required this.index,
    required this.item,
    required this.isNowPlaying,
    this.isPlaying = false,
    this.layout = TrackTableLayout.full,
    this.showIndex = true,
    this.onTap,
    this.onAction,
    this.onContextMenu,
    this.onCancel,
    this.showDisabledDownloadScaffold = false,
    this.showLikeHeart = true,
    super.key,
  });

  final int index;
  final TrackListItem item;
  final bool isNowPlaying;

  /// Con [isNowPlaying], si el reproductor local suena de verdad (no en
  /// pausa). Mismo criterio que `TrackRow.isPlaying` (`D-122`): nunca sale de
  /// `item.playbackState`, que es la foto del servidor.
  final bool isPlaying;
  final TrackTableLayout layout;

  /// Los resultados de búsqueda no llevan columna `#` (D:L268).
  final bool showIndex;
  final VoidCallback? onTap;

  /// Cubre tanto la acción protagonista de la fila como `like`/`unlike` del
  /// corazón.
  final ValueChanged<TrackAction>? onAction;

  /// Menú contextual con clic derecho (`D-11`); recibe dónde se hizo el clic
  /// para abrir el menú ahí.
  final ValueChanged<Offset>? onContextMenu;

  /// `null` oculta la columna ✕: solo la pantalla de descargas la pasa.
  final VoidCallback? onCancel;

  /// M6 §6.3: opción aditiva, apagada por defecto -- ver
  /// `track_row.dart shouldShowDisabledDownloadScaffold`.
  final bool showDisabledDownloadScaffold;

  /// `false` en las filas del proveedor: no son de la biblioteca y un corazón
  /// no tendría a qué dar like (revisión (i), B1). El catálogo lo deja en
  /// `true`.
  final bool showLikeHeart;

  bool get _isCompact => layout == TrackTableLayout.compact;

  @override
  Widget build(BuildContext context) {
    return LayoutBuilder(
      builder: (BuildContext context, BoxConstraints constraints) =>
          _build(trackTableShowsAlbum(layout, constraints.maxWidth)),
    );
  }

  Widget _build(bool showAlbum) {
    final Availability availability = item.availability;
    final bool dimmed =
        item.isUpstreamUnavailable ||
        availability == Availability.notAvailable ||
        availability == Availability.failed;

    return Hoverable(
      onTap: onTap,
      builder: (bool hovered) => GestureDetector(
        onSecondaryTapUp: onContextMenu == null
            ? null
            : (TapUpDetails details) => onContextMenu!(details.globalPosition),
        child: Container(
          constraints: BoxConstraints(minHeight: _isCompact ? 56 : 58),
          padding: EdgeInsets.symmetric(horizontal: _isCompact ? 8 : 12),
          decoration: BoxDecoration(
            color: hovered ? const Color(0x0DFFFFFF) : null,
            borderRadius: BorderRadius.circular(_isCompact ? 10 : 11),
          ),
          child: Row(
            children: <Widget>[
              if (showIndex) ...<Widget>[
                SizedBox(
                  width: _isCompact ? 26 : 34,
                  child: Text(
                    '$index',
                    textAlign: TextAlign.right,
                    style: AppTypography.rowTrailing.copyWith(
                      fontSize: 12.5,
                      color: AppColors.textMuted,
                    ),
                  ),
                ),
                _gap,
              ],
              Expanded(child: _titleCell(dimmed)),
              if (showAlbum) ...<Widget>[
                _gap,
                SizedBox(
                  width: 190,
                  child: Text(
                    item.track.albumName ?? '',
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: AppTypography.caption.copyWith(
                      fontSize: 12,
                      color: AppColors.textFaint,
                    ),
                  ),
                ),
              ],
              _gap,
              SizedBox(width: _isCompact ? 116 : 170, child: _stateCell()),
              _gap,
              SizedBox(
                width: _isCompact ? 48 : 60,
                child: Text(
                  item.duration == null
                      ? ''
                      : AppStrings.trackDurationLabel(item.duration!),
                  textAlign: TextAlign.right,
                  style: AppTypography.rowTrailing.copyWith(
                    fontSize: 12,
                    color: AppColors.textFaint,
                  ),
                ),
              ),
              _gap,
              _actionCell(),
              if (onCancel != null) ...<Widget>[_gap, _cancelCell()],
            ],
          ),
        ),
      ),
    );
  }

  SizedBox get _gap => SizedBox(width: _isCompact ? 10 : 14);

  Widget _titleCell(bool dimmed) {
    final Color titleColor = isNowPlaying
        ? AppColors.blueLight
        : item.isUpstreamUnavailable ||
              item.availability == Availability.notAvailable
        ? AppColors.textSecondary
        : AppColors.textPrimary;
    return Row(
      children: <Widget>[
        if (item.artwork == null)
          ArtworkImage.server(
            artworkId: item.track.artworkId,
            fallbackText: item.track.artworkFallbackText,
            size: _isCompact ? 40 : 42,
            radius: BorderRadius.circular(_isCompact ? 8 : 9),
            initialsFontSize: _isCompact ? 12.5 : 13,
            gloss: CoverGloss.none,
            dimmed: dimmed,
            nowPlaying: isNowPlaying,
            isPlaying: isPlaying,
          )
        else
          ArtworkImage(
            artwork: item.artwork,
            fallbackText: item.track.artworkFallbackText,
            size: _isCompact ? 40 : 42,
            radius: BorderRadius.circular(_isCompact ? 8 : 9),
            initialsFontSize: _isCompact ? 12.5 : 13,
            gloss: CoverGloss.none,
            dimmed: dimmed,
            nowPlaying: isNowPlaying,
            isPlaying: isPlaying,
          ),
        SizedBox(width: _isCompact ? 11 : 12),
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            mainAxisSize: MainAxisSize.min,
            children: <Widget>[
              Text(
                item.track.title,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: AppTypography.rowTitle.copyWith(
                  fontSize: _isCompact ? 13.5 : 14,
                  color: titleColor,
                ),
              ),
              const SizedBox(height: 3),
              Text(
                item.track.artistName,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: AppTypography.caption.copyWith(
                  fontSize: _isCompact ? 11.5 : 12,
                ),
              ),
            ],
          ),
        ),
      ],
    );
  }

  Widget _stateCell() {
    final Availability availability = item.availability;
    if (item.isUpstreamUnavailable) {
      return const Align(
        alignment: Alignment.centerLeft,
        child: _NoLongerAvailableChip(),
      );
    }
    if (availability == Availability.available) {
      return const SizedBox.shrink();
    }
    final DownloadProgress? progress = item.downloadProgress;
    if (availability == Availability.downloading && progress != null) {
      return Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        mainAxisSize: MainAxisSize.min,
        children: <Widget>[
          DownloadProgressBar(
            fraction: progress.determinateFraction,
            height: 4,
            trackColor: const Color(0x17FFFFFF),
            gradient: AppGradients.progressCyan,
          ),
          const SizedBox(height: 5),
          Text(
            AppStrings.desktopDownloadMeta(progress),
            maxLines: 1,
            overflow: TextOverflow.ellipsis,
            style: AppTypography.downloadMeta.copyWith(
              fontSize: 10.5,
              color: AppColors.blueLight,
            ),
          ),
        ],
      );
    }
    return Align(
      alignment: Alignment.centerLeft,
      child: StateChip(availability: availability, shell: MeloraShell.desktop),
    );
  }

  Widget _actionCell() {
    final TrackAction? action = primaryTrackActionFor(item);
    final double width = trackTableActionWidth(layout);
    final Widget? pill = switch (action) {
      TrackAction.download => _Pill(
        label: AppStrings.actionDownload,
        gradient: AppGradients.actionCyan,
        onTap: () => onAction?.call(TrackAction.download),
      ),
      TrackAction.retryDownload => _Pill(
        label: AppStrings.actionRetryDownload,
        color: AppColors.error.withValues(alpha: 0.9),
        onTap: () => onAction?.call(TrackAction.retryDownload),
      ),
      TrackAction.choosePick => _Pill(
        label: AppStrings.rowActionChoose,
        color: AppColors.violet,
        onTap: () => onAction?.call(TrackAction.choosePick),
      ),
      _ => null,
    };
    if (pill == null &&
        showDisabledDownloadScaffold &&
        shouldShowDisabledDownloadScaffold(item)) {
      return SizedBox(
        width: width,
        child: const Align(
          alignment: Alignment.centerRight,
          child: _DisabledPill(),
        ),
      );
    }
    if (pill != null) {
      return SizedBox(
        width: width,
        child: Align(alignment: Alignment.centerRight, child: pill),
      );
    }
    // El servidor decide si la fila admite like: sin `like` en
    // `available_actions` no hay corazón (M10 C4).
    if (!showLikeHeart || !item.offersLike) {
      return SizedBox(width: width);
    }
    return SizedBox(
      width: width,
      child: Align(
        alignment: Alignment.centerRight,
        child: _LikeHeart(item: item, onAction: onAction),
      ),
    );
  }

  Widget _cancelCell() {
    return Tooltip(
      message: AppStrings.downloadsCancelRequest,
      child: Hoverable(
        onTap: onCancel,
        builder: (bool hovered) => Container(
          width: 30,
          height: 30,
          decoration: BoxDecoration(
            shape: BoxShape.circle,
            color: hovered
                ? AppColors.tint(AppColors.error, 0.2)
                : const Color(0x0DFFFFFF),
          ),
          child: Icon(
            Icons.close,
            size: 13,
            color: hovered ? AppColors.errorLight : AppColors.textMuted,
          ),
        ),
      ),
    );
  }
}

/// Corazón de la última columna. Lo que el usuario acaba de hacer
/// (`likedOverrides`) manda sobre el `user_state` con el que llegó la fila.
class _LikeHeart extends ConsumerWidget {
  const _LikeHeart({required this.item, required this.onAction});

  final TrackListItem item;
  final ValueChanged<TrackAction>? onAction;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final bool isLiked = ref.watch(
      librarySavesControllerProvider.select(
        (LibrarySavesState saves) => saves.isTrackLiked(
          item.track.id,
          rowSaysLiked: item.userState.isLiked,
        ),
      ),
    );
    return Tooltip(
      message: isLiked ? AppStrings.actionUnlike : AppStrings.actionLike,
      child: Hoverable(
        onTap: () =>
            onAction?.call(isLiked ? TrackAction.unlike : TrackAction.like),
        builder: (bool hovered) => Container(
          width: 30,
          height: 30,
          decoration: BoxDecoration(
            shape: BoxShape.circle,
            color: hovered ? const Color(0x14FFFFFF) : null,
          ),
          child: Icon(
            isLiked ? Icons.favorite_rounded : Icons.favorite_border_rounded,
            size: 15,
            color: isLiked ? AppColors.pinkLight : AppColors.textFaint,
          ),
        ),
      ),
    );
  }
}

/// Píldora "Download" apagada de la tabla de escritorio (M6 §6.3): mismas
/// medidas que [_Pill], sin `onTap` y con los colores neutros de un control
/// deshabilitado.
class _DisabledPill extends StatelessWidget {
  const _DisabledPill();

  @override
  Widget build(BuildContext context) {
    return Semantics(
      button: true,
      enabled: false,
      label: AppStrings.actionDownload,
      child: Container(
        height: 30,
        padding: const EdgeInsets.symmetric(horizontal: 12),
        decoration: BoxDecoration(
          color: AppColors.ghostFillStrong,
          borderRadius: BorderRadius.circular(99),
        ),
        child: Center(
          widthFactor: 1,
          child: Text(
            AppStrings.actionDownload,
            style: AppTypography.buttonSmall.copyWith(
              fontSize: 11,
              color: AppColors.textDisabled,
            ),
          ),
        ),
      ),
    );
  }
}

class _Pill extends StatelessWidget {
  const _Pill({
    required this.label,
    required this.onTap,
    this.gradient,
    this.color,
  });

  final String label;
  final VoidCallback onTap;
  final Gradient? gradient;
  final Color? color;

  @override
  Widget build(BuildContext context) {
    return Hoverable(
      onTap: onTap,
      builder: (bool hovered) => Container(
        height: 30,
        padding: const EdgeInsets.symmetric(horizontal: 12),
        decoration: BoxDecoration(
          gradient: gradient,
          color: color,
          borderRadius: BorderRadius.circular(99),
        ),
        foregroundDecoration: hovered
            ? BoxDecoration(
                color: const Color(0x1FFFFFFF),
                borderRadius: BorderRadius.circular(99),
              )
            : null,
        // widthFactor 1: la píldora se ajusta al texto en vez de ocupar todo
        // el ancho que le deja la columna.
        child: Center(
          widthFactor: 1,
          child: Text(
            label,
            style: AppTypography.buttonSmall.copyWith(
              fontSize: 11,
              color: Colors.white,
            ),
          ),
        ),
      ),
    );
  }
}

/// Etiqueta de una fila retirada del proveedor (D-258): píldora neutra, como
/// «Not on server»; el texto es la señal que no depende del color.
class _NoLongerAvailableChip extends StatelessWidget {
  const _NoLongerAvailableChip();

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
      decoration: BoxDecoration(
        color: AppColors.ghostFillStrong,
        borderRadius: BorderRadius.circular(99),
      ),
      child: Text(
        AppStrings.trackNoLongerAvailable,
        maxLines: 1,
        overflow: TextOverflow.ellipsis,
        style: AppTypography.statusLabel.copyWith(
          fontSize: 10.5,
          color: AppColors.textMuted,
        ),
      ),
    );
  }
}
