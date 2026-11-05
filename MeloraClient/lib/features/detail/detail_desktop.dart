/// Detalle de escritorio —álbum, artista, playlist y mix—, copiado del
/// prototipo (D:L422-543): hero teñido con portada de 196 px y título de
/// 46 px, botones con texto, tarjeta de estado y la tabla de pistas.
///
/// Lo usa `DetailScaffold` cuando el shell es de escritorio, con los mismos
/// datos que el móvil: las filas vienen ya construidas por
/// `CatalogController` (`D-83`, `D-82` §15) y las acciones son las mismas.
///
/// Sin botón atrás en el hero: en escritorio está en la barra de título.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/theme/app_colors.dart';
import '../../app/theme/app_gradients.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../data/api/playlists_repository.dart' show UnresolvedPlaylistItem;
import '../../domain/artwork.dart';
import '../../domain/playback_context.dart';
import '../../domain/track.dart';
import '../../domain/track_list.dart';
import '../../state/playback_controller.dart';
import '../../state/playlist_view_sort.dart';
import '../../ui/artwork_image.dart';
import '../../ui/playlist_cover.dart';
import '../../ui/hoverable.dart';
import '../../ui/rotation_highlight.dart';
import '../../ui/strings/app_strings.dart';
import '../../ui/track_table_header.dart';
import '../../ui/track_table_row.dart';
import '../search/external_track_item.dart';
import 'bulk_download_action.dart';
import 'desktop_track_menu.dart';
import 'detail_scaffold.dart';
import 'playlist_sort_bar.dart';
import 'unresolved_playlist_rows.dart';

class DesktopDetailView extends ConsumerWidget {
  const DesktopDetailView({
    required this.list,
    required this.kicker,
    required this.meta,
    required this.coverArtwork,
    this.coverArtworkId,
    this.coverTiles,
    required this.coverGradientKey,
    required this.coverInitials,
    required this.circleCover,
    required this.extraButtons,
    required this.extraSections,
    this.leadingSections = const <Widget>[],
    required this.emptyMessage,
    this.emptyIsBusy = false,
    this.showDisabledDownloadScaffold = false,
    this.showPlaybackButtons = true,
    this.inertTrackIds = const <String>{},
    this.playbackContext = PlaybackContext.other,
    this.playFromRouteTarget,
    this.showPriorityNote = true,
    this.rowKeys,
    this.viewSortPlaylistId,
    this.onReorderRows,
    this.metaExtra,
    this.unresolvedSlots = const <UnresolvedRowSlot>[],
    this.onPickUnresolved,
    this.onRemoveUnresolved,
    super.key,
  });

  /// Ver `DetailScaffold.metaExtra` y las filas sin pista.
  final Widget? metaExtra;
  final List<UnresolvedRowSlot> unresolvedSlots;
  final ValueChanged<UnresolvedPlaylistItem>? onPickUnresolved;
  final ValueChanged<UnresolvedPlaylistItem>? onRemoveUnresolved;

  /// Ver `DetailScaffold.onReorderRows`.
  final ReorderCallback? onReorderRows;

  /// Ver `DetailScaffold.playbackContext`.
  final PlaybackContext playbackContext;

  /// Ver `DetailScaffold.playFromRouteTarget`.
  final String? playFromRouteTarget;

  /// Ver `DetailScaffold.showPriorityNote`.
  final bool showPriorityNote;

  /// Ver `DetailScaffold.rowKeys`.
  final List<Key>? rowKeys;

  /// Ver `DetailScaffold.viewSortPlaylistId`.
  final String? viewSortPlaylistId;

  final TrackList list;
  final String kicker;
  final String meta;
  final Artwork? coverArtwork;

  /// Carátula del servidor; ver `DetailScaffold.coverArtworkId`.
  final String? coverArtworkId;

  /// Ver `DetailScaffold.coverTiles`.
  final List<String>? coverTiles;
  final String? coverGradientKey;
  final String? coverInitials;
  final bool circleCover;
  final List<Widget> extraButtons;

  /// Ver `DetailScaffold.leadingSections`.
  final List<Widget> leadingSections;

  final List<Widget> extraSections;
  final String? emptyMessage;

  /// Ver `DetailScaffold.emptyIsBusy`.
  final bool emptyIsBusy;

  /// M6 §6.3: opción aditiva, apagada por defecto -- ver
  /// `track_row.dart shouldShowDisabledDownloadScaffold`.
  final bool showDisabledDownloadScaffold;

  /// Ver `DetailScaffold.showPlaybackButtons`.
  final bool showPlaybackButtons;

  /// Ver `DetailScaffold.inertTrackIds`.
  final Set<String> inertTrackIds;

  /// Fila del proveedor: su Download va por [requestExternalDownload], nunca
  /// por [handleTrackAction]. Sin toque ni menú contextual.
  Widget _externalRow(
    BuildContext context,
    WidgetRef ref,
    int index,
    TrackListItem item,
  ) {
    final TrackListItem shown = watchExternalItem(ref, item);
    return RotationHighlight(
      highlightKey: item.track.id,
      borderRadius: 11,
      child: TrackTableRow(
        index: index + 1,
        item: shown,
        isNowPlaying: false,
        showLikeHeart: false,
        onTap: externalRowTapHandler(context, ref, shown),
        onAction: (TrackAction action) {
          handleExternalAction(context, ref, shown, action);
        },
      ),
    );
  }

  Widget _row(
    BuildContext context,
    WidgetRef ref,
    PlaybackSessionState playback,
    int i, {
    required int number,
  }) {
    final TrackListItem item = list.items[i];
    if (inertTrackIds.contains(item.track.id)) {
      return _externalRow(context, ref, number - 1, item);
    }
    return RotationHighlight(
      highlightKey: item.track.id,
      borderRadius: 11,
      child: TrackTableRow(
        index: number,
        item: item,
        isNowPlaying: item.track.id == playback.currentTrackId,
        isPlaying: playback.isPlayingTrackId(item.track.id),
        showDisabledDownloadScaffold: showDisabledDownloadScaffold,
        onTap: () => handleTrackAction(
          context,
          ref,
          item,
          TrackAction.play,
          playbackContext: playbackContext,
          bulkId: list.activeBulkId,
        ),
        onAction: (TrackAction action) => handleTrackAction(
          context,
          ref,
          item,
          action,
          playbackContext: playbackContext,
          bulkId: list.activeBulkId,
        ),
        onContextMenu: (Offset position) => showDesktopTrackMenu(
          context,
          ref,
          item,
          position,
          playbackContext: playbackContext,
          bulkId: list.activeBulkId,
        ),
      ),
    );
  }

  Key? _keyOf(MergedRow row) {
    final UnresolvedPlaylistItem? gap = row.unresolved;
    if (gap != null) {
      return ValueKey<String>('unresolved-${gap.itemId}');
    }
    return rowKeys?[row.trackIndex!];
  }

  Widget _mergedRow(
    BuildContext context,
    WidgetRef ref,
    PlaybackSessionState playback,
    List<MergedRow> merged,
    int m,
  ) {
    final UnresolvedPlaylistItem? gap = merged[m].unresolved;
    if (gap == null) {
      return _row(context, ref, playback, merged[m].trackIndex!, number: m + 1);
    }
    return UnresolvedPlaylistRow(
      item: gap,
      shell: MeloraShell.desktop,
      index: m + 1,
      onPick: () => onPickUnresolved?.call(gap),
      onRemove: onRemoveUnresolved == null
          ? null
          : () => onRemoveUnresolved!(gap),
    );
  }

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final PlaybackSessionState playback = ref.watch(playbackControllerProvider);
    final String gradientKey =
        coverGradientKey ?? coverArtwork?.placeholderGradient ?? 'mix';
    final List<MergedRow> merged = mergeRows(
      list.items.length,
      unresolvedSlots,
    );

    return ListView(
      children: <Widget>[
        _Hero(
          tint: AppGradients.coverTint(gradientKey),
          cover: coverTiles != null
              ? PlaylistCover(
                  tiles: coverTiles!,
                  fallbackLabel: list.title,
                  gradientKey: coverGradientKey,
                  size: 196,
                  radius: BorderRadius.circular(18),
                  initialsFontSize: 58,
                )
              : coverArtworkId == null
              ? ArtworkImage(
                  artwork: coverArtwork,
                  gradientKey: coverGradientKey,
                  initials: coverInitials,
                  fallbackText: list.title,
                  size: 196,
                  radius: BorderRadius.circular(18),
                  circle: circleCover,
                  initialsFontSize: 58,
                )
              : ArtworkImage.server(
                  artworkId: coverArtworkId!,
                  gradientKey: coverGradientKey,
                  initials: coverInitials,
                  fallbackText: list.title,
                  size: 196,
                  radius: BorderRadius.circular(18),
                  circle: circleCover,
                  initialsFontSize: 58,
                ),
          kicker: kicker,
          title: list.title,
          meta: meta,
          metaExtra: metaExtra,
          buttons: <Widget>[
            if (showPlaybackButtons) ...<Widget>[
              _PlayButton(
                onTap: list.items.isEmpty
                    ? null
                    : () => playList(
                        ref,
                        list,
                        playbackContext: playbackContext,
                        fromRouteTarget: playFromRouteTarget,
                      ),
              ),
              // Interruptor, no acción: es el mismo aleatorio del reproductor
              // y decide en qué orden suena "Play".
              HeroSquareButton(
                icon: Icons.shuffle_rounded,
                tooltip: AppStrings.albumShuffle,
                active: playback.shuffle,
                onPressed: () => ref
                    .read(playbackControllerProvider.notifier)
                    .toggleShuffle(),
              ),
              if (showsBulkDownloadButton(ref, list))
                BulkDownloadButton(list: list),
            ],
            ...extraButtons,
          ],
        ),
        Padding(
          padding: const EdgeInsets.fromLTRB(30, 6, 30, 34),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: <Widget>[
              if (list.summary.available < list.summary.total) ...<Widget>[
                _StatusCard(list: list, showPriorityNote: showPriorityNote),
                const SizedBox(height: 22),
              ],
              for (final Widget section in leadingSections) ...<Widget>[
                section,
                const SizedBox(height: 22),
              ],
              if (list.items.isEmpty &&
                  unresolvedSlots.isEmpty &&
                  emptyMessage != null)
                Padding(
                  padding: const EdgeInsets.only(top: 36),
                  child: DetailEmptyBody(
                    message: emptyMessage!,
                    isBusy: emptyIsBusy,
                    shell: MeloraShell.desktop,
                  ),
                )
              else ...<Widget>[
                if (viewSortPlaylistId != null) ...<Widget>[
                  PlaylistSortBar(playlistId: viewSortPlaylistId!),
                  const SizedBox(height: 4),
                ],
                TrackTableHeader(
                  sort: viewSortPlaylistId == null
                      ? null
                      : ref.watch(
                              playlistViewSortProvider,
                            )[viewSortPlaylistId!] ??
                            PlaylistViewSort.saved,
                  onSort: viewSortPlaylistId == null
                      ? null
                      : (PlaylistViewSortKey key) => ref
                            .read(playlistViewSortProvider.notifier)
                            .choose(viewSortPlaylistId!, key),
                ),
                const SizedBox(height: 2),
                if (onReorderRows != null)
                  ReorderableListView.builder(
                    shrinkWrap: true,
                    physics: const NeverScrollableScrollPhysics(),
                    buildDefaultDragHandles: false,
                    itemCount: merged.length,
                    onReorder: onReorderRows!,
                    itemBuilder: (BuildContext context, int m) =>
                        ReorderableDragStartListener(
                          key: _keyOf(merged[m]),
                          index: m,
                          // Una fila sin pista no se arrastra (no hay nada que
                          // mover a mano), pero sí cuenta en los índices.
                          enabled: merged[m].unresolved == null,
                          child: Padding(
                            padding: const EdgeInsets.only(bottom: 2),
                            child: _mergedRow(
                              context,
                              ref,
                              playback,
                              merged,
                              m,
                            ),
                          ),
                        ),
                  )
                else
                  for (int m = 0; m < merged.length; m++)
                    Padding(
                      key: _keyOf(merged[m]),
                      padding: const EdgeInsets.only(bottom: 2),
                      child: _mergedRow(context, ref, playback, merged, m),
                    ),
              ],
              for (final Widget section in extraSections) ...<Widget>[
                const SizedBox(height: 22),
                section,
              ],
            ],
          ),
        ),
      ],
    );
  }
}

/// Hero (D:L424-441).
class _Hero extends StatelessWidget {
  const _Hero({
    required this.tint,
    required this.cover,
    required this.kicker,
    required this.title,
    required this.meta,
    required this.metaExtra,
    required this.buttons,
  });

  final Widget? metaExtra;
  final Color tint;
  final Widget cover;
  final String kicker;
  final String title;
  final String meta;
  final List<Widget> buttons;

  @override
  Widget build(BuildContext context) {
    return DecoratedBox(
      decoration: BoxDecoration(
        gradient: LinearGradient(
          begin: Alignment.topCenter,
          end: Alignment.bottomCenter,
          colors: <Color>[tint.withValues(alpha: 0.5), AppColors.app],
        ),
      ),
      child: Padding(
        padding: const EdgeInsets.fromLTRB(30, 34, 30, 26),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.end,
          children: <Widget>[
            DecoratedBox(
              decoration: const BoxDecoration(
                boxShadow: <BoxShadow>[
                  BoxShadow(
                    color: Color(0xF2000000),
                    blurRadius: 60,
                    offset: Offset(0, 34),
                    spreadRadius: -26,
                  ),
                ],
              ),
              child: cover,
            ),
            const SizedBox(width: 24),
            Expanded(
              child: Padding(
                padding: const EdgeInsets.only(bottom: 6),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: <Widget>[
                    Text(
                      kicker.toUpperCase(),
                      style: AppTypography.heroKicker.copyWith(
                        fontSize: 11,
                        letterSpacing: 1.6,
                        color: AppColors.textSecondary,
                      ),
                    ),
                    const SizedBox(height: 12),
                    Text(
                      title,
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                      style: AppTypography.heroDesktop.copyWith(
                        height: 1.05,
                        letterSpacing: -2,
                      ),
                    ),
                    const SizedBox(height: 12),
                    Text(
                      meta,
                      style: AppTypography.caption.copyWith(fontSize: 13.5),
                    ),
                    if (metaExtra != null) ...<Widget>[
                      const SizedBox(height: 6),
                      metaExtra!,
                    ],
                    if (buttons.isNotEmpty) ...<Widget>[
                      const SizedBox(height: 18),
                      Wrap(spacing: 10, runSpacing: 10, children: buttons),
                    ],
                  ],
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }
}

/// "Play" del hero: 46 px, degradado cian (D:L436).
class _PlayButton extends StatelessWidget {
  const _PlayButton({required this.onTap});

  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    return Hoverable(
      onTap: onTap,
      builder: (bool hovered) => Container(
        height: 46,
        padding: const EdgeInsets.symmetric(horizontal: 26),
        decoration: BoxDecoration(
          gradient: AppGradients.ctaCyan,
          borderRadius: BorderRadius.circular(12),
          boxShadow: const <BoxShadow>[
            BoxShadow(
              color: Color(0xE68B3DFF),
              blurRadius: 32,
              offset: Offset(0, 16),
              spreadRadius: -16,
            ),
          ],
        ),
        foregroundDecoration: hovered
            ? BoxDecoration(
                color: const Color(0x1AFFFFFF),
                borderRadius: BorderRadius.circular(12),
              )
            : null,
        child: Center(
          widthFactor: 1,
          child: Text(
            AppStrings.albumPlay,
            style: AppTypography.button.copyWith(
              fontSize: 14,
              color: Colors.white,
            ),
          ),
        ),
      ),
    );
  }
}

/// Botón con texto del hero de escritorio (D:L437-438): 46 px, fondo y
/// borde suaves. Es la versión de escritorio de `HeroSquareButton`.
class DesktopHeroButton extends StatelessWidget {
  const DesktopHeroButton({
    required this.icon,
    required this.label,
    required this.onPressed,
    required this.active,
    required this.disabledReason,
    this.busy = false,
    super.key,
  });

  final IconData icon;
  final String label;
  final VoidCallback? onPressed;
  final bool active;
  final String? disabledReason;

  /// Hay una petición en vuelo: el icono pasa a ser [BusyGlyph].
  final bool busy;

  @override
  Widget build(BuildContext context) {
    final bool enabled = onPressed != null;
    final Color foreground = !enabled
        ? AppColors.textDisabled
        : active
        ? AppColors.blueLight
        : AppColors.textPrimary;
    return Tooltip(
      message: enabled ? '' : (disabledReason ?? ''),
      child: Hoverable(
        onTap: onPressed,
        builder: (bool hovered) => Container(
          height: 46,
          padding: const EdgeInsets.symmetric(horizontal: 18),
          decoration: BoxDecoration(
            color: active
                ? AppColors.tint(AppColors.blue, 0.16)
                : hovered && enabled
                ? const Color(0x1AFFFFFF)
                : const Color(0x12FFFFFF),
            borderRadius: BorderRadius.circular(12),
            border: Border.all(
              color: active
                  ? AppColors.tint(AppColors.blue, 0.5)
                  : const Color(0x1CFFFFFF),
            ),
          ),
          child: Row(
            mainAxisSize: MainAxisSize.min,
            children: <Widget>[
              if (busy)
                BusyGlyph(size: 16, color: foreground)
              else
                Icon(icon, size: 16, color: foreground),
              const SizedBox(width: 8),
              Text(
                label,
                style: AppTypography.button.copyWith(
                  fontSize: 13,
                  color: foreground,
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

/// Tarjeta de estado (D:L445-455): chips con cuántas pistas hay en cada
/// estado y, si hay algo en marcha, la nota del orden de descarga.
class _StatusCard extends StatelessWidget {
  const _StatusCard({required this.list, required this.showPriorityNote});

  final TrackList list;
  final bool showPriorityNote;

  @override
  Widget build(BuildContext context) {
    final TrackListDownloadSummary s = list.summary;
    final int notAvailable =
        s.total -
        s.available -
        s.downloading -
        s.queued -
        s.needsPick -
        s.failed -
        s.matching;
    final List<(Availability, int)> chips = <(Availability, int)>[
      (Availability.available, s.available),
      (Availability.downloading, s.downloading),
      (Availability.queued, s.queued),
      (Availability.needsPick, s.needsPick),
      (Availability.matching, s.matching),
      (Availability.failed, s.failed),
      (Availability.notAvailable, notAvailable),
    ].where(((Availability, int) c) => c.$2 > 0).toList();
    final bool inProgress =
        showPriorityNote && (s.downloading > 0 || s.queued > 0);

    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 17, vertical: 15),
      decoration: BoxDecoration(
        color: AppColors.surface,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: AppColors.cardBorder),
      ),
      child: Wrap(
        spacing: 18,
        runSpacing: 12,
        crossAxisAlignment: WrapCrossAlignment.center,
        children: <Widget>[
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: <Widget>[
              for (final (Availability, int) chip in chips)
                StateCountChip(availability: chip.$1, count: chip.$2),
            ],
          ),
          if (inProgress)
            ConstrainedBox(
              constraints: const BoxConstraints(minWidth: 240, maxWidth: 520),
              child: Text(
                AppStrings.detailPriorityNote,
                style: AppTypography.caption.copyWith(height: 1.5),
              ),
            ),
        ],
      ),
    );
  }
}
