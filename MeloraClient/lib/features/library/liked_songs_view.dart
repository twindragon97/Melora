/// Cuerpo de Liked Songs que comparten las dos shells (M10 C6): barra de Play,
/// Shuffle y vista, y las filas que cada shell pinta a su manera.
///
/// El marco (cabecera móvil, pestañas de escritorio) y las filas son de cada
/// shell; aquí vive lo que no debe divergir: la carga de todas las páginas, el
/// filtro de los likes quitados, la vista local y el contexto `liked_songs`.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/theme/app_colors.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../domain/playback_context.dart';
import '../../domain/track_list.dart';
import '../../state/liked_songs_controller.dart';
import '../../state/liked_view_sort.dart';
import '../../state/library_saves_controller.dart';
import '../../state/playback_controller.dart';
import '../../state/polling_lifecycle.dart';
import '../../state/server_catalog_controller.dart';
import '../../ui/button_size.dart';
import '../../ui/error_state.dart';
import '../../ui/ghost_button.dart';
import '../../ui/loading_state.dart';
import '../../ui/melora_sheet.dart';
import '../../ui/strings/app_strings.dart';
import '../../data/api/bulk_downloads_repository.dart' show BulkSource;
import '../detail/bulk_download_action.dart';
import '../downloads/download_row_overlay.dart';
import '../downloads/list_header_refresh.dart';
import '../detail/detail_scaffold.dart'
    show HeroSquareButton, PlayButton, playList;

String likedSortKeyLabel(LikedViewSortKey key) => switch (key) {
  LikedViewSortKey.dateLiked => AppStrings.likedSortByDateLiked,
  LikedViewSortKey.title => AppStrings.likedSortByTitle,
  LikedViewSortKey.artist => AppStrings.likedSortByArtist,
  LikedViewSortKey.album => AppStrings.likedSortByAlbum,
};

class LikedSongsView extends ConsumerStatefulWidget {
  const LikedSongsView({
    required this.shell,
    required this.rowsBuilder,
    required this.empty,
    super.key,
  });

  final MeloraShell shell;

  /// Las filas de la shell, con el contexto `liked_songs` ya aplicado por quien
  /// las construye ([likedSongsPlaybackContext]).
  final Widget Function(List<TrackListItem> items) rowsBuilder;
  final Widget empty;

  @override
  ConsumerState<LikedSongsView> createState() => _LikedSongsViewState();
}

/// El contexto con que suena cualquier pista tocada desde Liked.
const PlaybackContext likedSongsPlaybackContext = PlaybackContext.likedSongs();

class _LikedSongsViewState extends ConsumerState<LikedSongsView>
    with WidgetsBindingObserver {
  // Capturado en `initState`: `dispose` no puede leer `ref` con seguridad, y
  // la instancia del notifier no cambia mientras el provider siga vivo.
  late final LikedSongsController _likedController;
  late final ListHeaderRefresh _headerRefresh;

  /// Liked es del servidor y se comparte entre dispositivos: se relee cada vez
  /// que se abre (D-195). Lo ya cargado se queda a la vista mientras tanto.
  @override
  void initState() {
    super.initState();
    _likedController = ref.read(likedSongsControllerProvider.notifier);
    WidgetsBinding.instance.addObserver(this);
    _likedController.attachPolling();
    _headerRefresh = ListHeaderRefresh(
      ref: ref,
      source: const BulkSource.liked(),
      items: () => <TrackListItem>[
        for (final entry in ref.read(likedSongsControllerProvider).entries)
          trackListItemFromResponse(entry.row),
      ],
      onRefresh: _refreshHeader,
      // Una foto del canal no trae las filas que salieron: Liked relee entera
      // (una vez por conexión), no sólo la cabecera.
      onResync: _reload,
    );
    Future<void>.microtask(_reload);
  }

  // Sondeo de descargas (D-161, como la pantalla de playlist): Flutter no
  // garantiza que un `Timer` siga vivo en segundo plano, así que se pausa
  // explícitamente y se reanuda sólo en `resumed`.
  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    applyPollingLifecycle(
      state,
      widget.shell,
      pause: _likedController.pausePolling,
      resume: _likedController.resumePolling,
    );
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _headerRefresh.dispose();
    _likedController.detachPolling();
    super.dispose();
  }

  void _reload() {
    if (mounted) {
      ref.read(likedSongsControllerProvider.notifier).reload();
    }
  }

  void _refreshHeader() {
    if (mounted) {
      unawaited(_likedController.refreshHeader());
    }
  }

  @override
  Widget build(BuildContext context) {
    final LikedSongsState liked = ref.watch(likedSongsControllerProvider);
    final LibrarySavesState saves = ref.watch(librarySavesControllerProvider);
    final LikedViewSort sort = ref.watch(likedViewSortProvider);

    if (liked.entries.isEmpty && liked.error != null) {
      return Padding(
        padding: const EdgeInsets.only(top: 36),
        child: ErrorState(
          icon: Icons.cloud_off,
          title: AppStrings.likedSongsLoadError,
          shell: widget.shell,
          onRetry: _reload,
        ),
      );
    }
    if (!liked.hasLoaded) {
      return const LoadingState(lineCount: 7);
    }

    // Quitar un like saca la fila al momento (y la devuelve si la escritura
    // falla) porque se lee el estado vivo, no se muta la lista recibida.
    final List<TrackListItem> visible = watchDownloadOverlay(ref, <TrackListItem>[
      for (final entry in liked.entries)
        if (saves.isTrackLiked(entry.row.track.id, rowSaysLiked: true))
          trackListItemFromResponse(entry.row),
    ]);
    if (visible.isEmpty) {
      return Padding(
        padding: EdgeInsets.only(
          top: widget.shell == MeloraShell.mobile ? 36 : 0,
        ),
        child: widget.empty,
      );
    }

    final List<TrackListItem> items = sortedLikedItems(visible, sort);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        _Toolbar(
          shell: widget.shell,
          // El título es el «Playing from» de la cola.
          list: TrackList(
            id: 'liked',
            kind: TrackListKind.liked,
            title: AppStrings.playingFromLikedSongs,
            items: items,
            summary: TrackListDownloadSummary.from(items),
            bulkSource: const BulkSource.liked(),
            activeBulk: liked.activeBulk,
            supportsBulkDownload: liked.supportsBulkDownload,
          ),
        ),
        widget.rowsBuilder(items),
        if (liked.error != null)
          Align(
            alignment: Alignment.centerLeft,
            child: GhostButton(
              label: AppStrings.retry,
              size: ButtonSize.medium,
              shell: widget.shell,
              onPressed: _reload,
            ),
          ),
      ],
    );
  }
}

/// Play, Shuffle (el mismo interruptor que el del reproductor) y la vista.
class _Toolbar extends ConsumerWidget {
  const _Toolbar({required this.shell, required this.list});

  final MeloraShell shell;
  final TrackList list;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final Widget shuffle = HeroSquareButton(
      icon: Icons.shuffle_rounded,
      tooltip: AppStrings.albumShuffle,
      active: ref.watch(playbackControllerProvider).shuffle,
      onPressed: () =>
          ref.read(playbackControllerProvider.notifier).toggleShuffle(),
    );
    final Widget buttons = shell == MeloraShell.mobile
        ? Row(
            children: <Widget>[
              Expanded(
                child: PlayButton(
                  list: list,
                  playbackContext: likedSongsPlaybackContext,
                ),
              ),
              const SizedBox(width: 10),
              shuffle,
              if (showsBulkDownloadButton(ref, list)) ...<Widget>[
                const SizedBox(width: 10),
                BulkDownloadButton(list: list),
              ],
            ],
          )
        : Wrap(
            spacing: 10,
            children: <Widget>[
              HeroSquareButton(
                icon: Icons.play_arrow_rounded,
                tooltip: AppStrings.albumPlay,
                onPressed: () => playList(
                  ref,
                  list,
                  playbackContext: likedSongsPlaybackContext,
                ),
              ),
              shuffle,
              if (showsBulkDownloadButton(ref, list))
                BulkDownloadButton(list: list),
            ],
          );
    return Padding(
      padding: const EdgeInsets.only(bottom: 8),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: <Widget>[buttons, const _SortBar()],
      ),
    );
  }
}

class _SortBar extends ConsumerWidget {
  const _SortBar();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final LikedViewSort sort = ref.watch(likedViewSortProvider);
    final String arrow = sort.descending ? '↓' : '↑';
    return Align(
      alignment: Alignment.centerLeft,
      child: Semantics(
        button: true,
        label: AppStrings.likedSortTitle,
        child: GestureDetector(
          behavior: HitTestBehavior.opaque,
          onTap: () => _openSheet(context, ref, sort),
          child: Padding(
            padding: const EdgeInsets.symmetric(vertical: 10),
            child: Row(
              mainAxisSize: MainAxisSize.min,
              children: <Widget>[
                const Icon(
                  Icons.swap_vert_rounded,
                  size: 18,
                  color: AppColors.textSecondary,
                ),
                const SizedBox(width: 6),
                Text(
                  '${AppStrings.playlistSortLabel}: '
                  '${likedSortKeyLabel(sort.key)} $arrow',
                  style: AppTypography.caption,
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }

  void _openSheet(BuildContext context, WidgetRef ref, LikedViewSort sort) {
    final LikedViewSortController controller = ref.read(
      likedViewSortProvider.notifier,
    );
    showMeloraSheet<void>(
      context: context,
      title: AppStrings.likedSortTitle,
      subtitle: AppStrings.playlistSortSubtitle,
      children: <Widget>[
        for (final LikedViewSortKey key in LikedViewSortKey.values)
          SheetRow(
            title: likedSortKeyLabel(key),
            tag: key == sort.key ? '✓' : null,
            onTap: () {
              closeMeloraSheet(context);
              controller.select(key);
            },
          ),
        SheetRow(
          title: AppStrings.playlistSortReverse,
          tag: sort.descending ? '✓' : null,
          onTap: () {
            closeMeloraSheet(context);
            controller.reverse();
          },
        ),
      ],
    );
  }
}
