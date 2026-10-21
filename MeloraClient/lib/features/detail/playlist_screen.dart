/// Playlist y mix (M:L1179-1186 sobre la plantilla de detalle).
///
/// Tres variantes, y la diferencia importa:
/// - **Propia**: editable (`D-10`). Botón de editar en el hero. Sus filas,
///   cabecera y estado salen del detalle del servidor (M9 C4); dos ítems de la
///   misma pista se ven ambos (`D-175`) y cada fila se identifica por `itemId`.
/// - **Importada de Spotify**: es una **copia**, no una sincronización
///   (`D-31`). Conserva su origen para un "Re-sync" manual que en M0 está
///   **visible pero deshabilitado**, con su motivo (§9.3).
/// - **Mix del sistema**: de **solo lectura** (`D-13`). No se edita; se puede
///   guardar como una playlist normal.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/layout_resolver.dart';
import '../../app/routing/routes.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/melora_shell.dart';
import '../../domain/mix.dart';
import '../../data/api/bulk_downloads_repository.dart'
    show BulkSource, BulkSourceKind;
import '../../data/api/playlists_repository.dart';
import '../../domain/playback_context.dart';
import '../../domain/track_list.dart';
import '../../mock/mock_catalog.dart' as mock_catalog;
import '../../mock/mock_mixes.dart' as mock_mixes;
import '../../state/catalog_controller.dart';
import '../../state/playlists_controller.dart';
import '../../state/polling_lifecycle.dart';
import '../../state/playlist_view_sort.dart';
import '../../state/server_catalog_controller.dart';
import '../../state/session_controller.dart';
import '../../ui/empty_state.dart';
import '../../ui/strings/app_strings.dart';
import '../downloads/download_row_overlay.dart';
import '../downloads/list_header_refresh.dart';
import '../playlists/reorder_playlist_item.dart';
import 'detail_meta.dart';
import 'detail_scaffold.dart';

class PlaylistScreen extends ConsumerStatefulWidget {
  const PlaylistScreen({required this.playlistId, super.key});

  final String playlistId;

  @override
  ConsumerState<PlaylistScreen> createState() => _PlaylistScreenState();
}

class _PlaylistScreenState extends ConsumerState<PlaylistScreen>
    with WidgetsBindingObserver {
  // Capturado en `initState`: `dispose` no puede leer `ref` con seguridad, y
  // la instancia del notifier no cambia mientras el provider siga vivo.
  late final PlaylistsController _playlistsController;
  late ListHeaderRefresh _headerRefresh;

  @override
  void initState() {
    super.initState();
    _playlistsController = ref.read(playlistsControllerProvider.notifier);
    WidgetsBinding.instance.addObserver(this);
    _playlistsController.setPollingTarget(widget.playlistId);
    _headerRefresh = _watchHeader();
    // Recarga cada vez que se abre (D-182). No se puede tocar el estado
    // durante el primer build.
    Future<void>.microtask(_open);
  }

  @override
  void didUpdateWidget(PlaylistScreen oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.playlistId != widget.playlistId) {
      _playlistsController.setPollingTarget(widget.playlistId);
      _headerRefresh.dispose();
      _headerRefresh = _watchHeader();
      Future<void>.microtask(_open);
    }
  }

  /// M19 C5b: un lote de esta playlist o una fila suya que cambia relee la
  /// cabecera (`active_bulk`), que el almacén no recalcula.
  ListHeaderRefresh _watchHeader() {
    final String playlistId = widget.playlistId;
    return ListHeaderRefresh(
      ref: ref,
      source: BulkSource(kind: BulkSourceKind.playlist, id: playlistId),
      items: () {
        final PlaylistDetail? detail = ref
            .read(playlistsControllerProvider)
            .details[playlistId]
            ?.detail;
        return <TrackListItem>[
          for (final PlaylistEntry entry in detail?.items ?? <PlaylistEntry>[])
            trackListItemFromResponse(entry.row),
        ];
      },
      onRefresh: () => unawaited(_playlistsController.openDetail(playlistId)),
    );
  }

  // Sondeo de descargas (D-161, como la pantalla de álbum): Flutter no
  // garantiza que un `Timer` siga vivo en segundo plano, así que se pausa
  // explícitamente y se reanuda sólo en `resumed`.
  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    applyPollingLifecycle(
      state,
      ref.read(meloraShellProvider),
      pause: _playlistsController.pausePolling,
      resume: _playlistsController.resumePolling,
    );
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _headerRefresh.dispose();
    // El objetivo es un recurso compartido entre pantallas de playlist: sólo
    // se borra si esta todavía es la dueña.
    if (_playlistsController.polledPlaylistId == widget.playlistId) {
      _playlistsController.setPollingTarget(null);
    }
    super.dispose();
  }

  void _open() {
    if (!mounted) {
      return;
    }
    ref
        .read(playlistsControllerProvider.notifier)
        .openDetail(widget.playlistId);
  }

  @override
  Widget build(BuildContext context) {
    final PlaylistDetailState? loaded = ref.watch(
      playlistsControllerProvider.select(
        (PlaylistsState s) => s.details[widget.playlistId],
      ),
    );
    final bool isDeleted = ref.watch(
      playlistsControllerProvider.select(
        (PlaylistsState s) => s.deletedIds.contains(widget.playlistId),
      ),
    );
    final PlaylistDetail? detail = loaded?.detail;

    if (isDeleted || loaded?.error == PlaylistsErrorCode.notFound) {
      return const _PlaylistMessage(
        icon: Icons.queue_music_outlined,
        message: AppStrings.playlistNotFound,
      );
    }
    if (detail == null) {
      if (loaded?.error != null) {
        return const _PlaylistMessage(
          icon: Icons.cloud_off_outlined,
          message: AppStrings.playlistLoadFailed,
        );
      }
      return const _PlaylistMessage(loading: true);
    }

    final PlaylistSummary playlist = detail.summary;
    final PlaylistViewSort viewSort =
        ref.watch(playlistViewSortProvider)[widget.playlistId] ??
        PlaylistViewSort.saved;
    final String owner =
        ref.watch(sessionControllerProvider).user?.username ?? '';
    // Orden de vista (D-176): sólo cambia lo que se pinta y lo que suena desde
    // aquí; el orden guardado y lo que se manda al servidor no se tocan.
    final List<PlaylistEntry> shownEntries = sortedPlaylistEntries(
      detail.items,
      viewSort,
    );
    final List<TrackListItem> items = watchDownloadOverlay(ref, <TrackListItem>[
      for (final PlaylistEntry entry in shownEntries)
        trackListItemFromResponse(entry.row),
    ]);
    final TrackList list = TrackList(
      id: playlist.id,
      kind: TrackListKind.playlist,
      title: playlist.name,
      items: items,
      // Los contadores salen de las filas reales del servidor: la tarjeta de
      // estado sólo cuenta lo que esas filas dicen.
      summary: TrackListDownloadSummary.from(items),
      supportsBulkDownload: detail.supportsBulkDownload,
      bulkSource: BulkSource(kind: BulkSourceKind.playlist, id: playlist.id),
      activeBulk: detail.activeBulk,
    );

    final String? description = playlist.description;
    final String counts = <String>[
      owner,
      ...songsAndMinutesLabel(
        trackCount: playlist.trackCount,
        totalSeconds: (detail.totalDurationMs / 1000).round(),
      ),
    ].where((String part) => part.isNotEmpty).join(' · ');

    return DetailScaffold(
      list: list,
      kicker: AppStrings.detailKindPlaylist,
      meta: description == null || description.isEmpty
          ? counts
          : '$counts\n$description',
      coverGradientKey: mock_catalog.coverGradientForList(playlist.id),
      playbackContext: PlaybackContext.playlist(playlist.id),
      // «Drag to reprioritise» no aplica hasta M14.
      showPriorityNote: false,
      viewSortPlaylistId: playlist.id,
      // Arrastrar (escritorio) sólo en el orden guardado: con otra vista los
      // índices de la tabla no son los del servidor (M9 C11, como Spotify).
      onReorderRows: viewSort == PlaylistViewSort.saved
          ? (int oldIndex, int newIndex) => unawaited(
              reorderPlaylistItem(
                ref,
                playlistId: playlist.id,
                items: detail.items,
                oldIndex: oldIndex,
                newIndex: newIndex,
              ),
            )
          : null,
      rowKeys: <Key>[
        for (final PlaylistEntry entry in shownEntries)
          ValueKey<String>(entry.itemId),
      ],
      extraButtons: <Widget>[
        HeroSquareButton(
          icon: Icons.edit_outlined,
          tooltip: AppStrings.playlistEdit,
          onPressed: () => context.push(Routes.playlistEdit(playlist.id)),
        ),
      ],
      emptyMessage: AppStrings.playlistEmpty,
    );
  }
}

/// Playlist sin detalle que enseñar: cargando, no encontrada (borrada o
/// ajena, el servidor no las distingue) o fallo de carga.
class _PlaylistMessage extends ConsumerWidget {
  const _PlaylistMessage({this.icon, this.message, this.loading = false});

  final IconData? icon;
  final String? message;
  final bool loading;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final MeloraShell shell = ref.watch(meloraShellProvider);
    final Widget body = loading
        ? const CircularProgressIndicator()
        : EmptyState(icon: icon!, title: message!, shell: shell);
    if (shell == MeloraShell.desktop) {
      return Center(child: body);
    }
    return Scaffold(
      backgroundColor: AppColors.app,
      body: Center(child: body),
    );
  }
}

/// Mix del sistema: misma anatomía que una playlist, pero de solo lectura.
class MixScreen extends ConsumerWidget {
  const MixScreen({required this.mixId, super.key});

  final String mixId;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final Mix? mix = mock_mixes.systemMixes
        .where((Mix m) => m.id == mixId)
        .firstOrNull;

    if (mix == null) {
      return const _NotFound(
        icon: Icons.auto_awesome_outlined,
        message: AppStrings.mixNotFound,
      );
    }

    final CatalogController catalog = ref.read(
      catalogControllerProvider.notifier,
    );
    final String name =
        ref.watch(sessionControllerProvider).user?.displayName ?? '';

    final TrackList list = buildDetailTrackList(
      ref,
      id: mix.id,
      kind: TrackListKind.mix,
      title: mix.name,
      trackIds: mix.trackIds,
    );

    return DetailScaffold(
      list: list,
      kicker: AppStrings.mixBadge(mix.strategy.name),
      meta: <String>[
        AppStrings.mixMadeFor(name),
        ...songsAndMinutes(catalog, mix.trackIds),
      ].join(' · '),
      coverGradientKey: mock_catalog.coverGradientForList(mix.id),
      // «Save as playlist» oculto hasta M23 (guardar mix): no hay forma de
      // crear una playlist real con los ids de atrezo del mix.
    );
  }
}

class _NotFound extends StatelessWidget {
  const _NotFound({required this.icon, required this.message});

  final IconData icon;
  final String message;

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: AppColors.app,
      body: Center(
        child: EmptyState(
          icon: icon,
          title: message,
          shell: MeloraShell.mobile,
        ),
      ),
    );
  }
}
