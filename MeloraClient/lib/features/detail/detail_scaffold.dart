/// Andamiaje compartido de las tres pantallas de detalle: álbum, artista y
/// playlist (`m0-client-architecture.md` §9.1 #6, #7 y #8, bloque B6c).
///
/// Las tres tienen la misma anatomía —hero con acciones, resumen agregado y
/// lista de pistas—, así que comparten este archivo en vez de repetir la
/// estructura tres veces. Lo que cambia entre ellas son las acciones del hero y
/// las secciones extra, que llegan por parámetro.
///
/// Regla que este archivo hace cumplir por construcción: **las filas vienen ya
/// construidas por `CatalogController`**, con la disponibilidad proyectada por
/// usuario (`D-83`) y las acciones derivadas del estado más los permisos
/// (`D-82` §15). Ninguna pantalla de detalle vuelve a decidir nada de eso.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/routing/routes.dart';
import '../../app/theme/app_spacing.dart';
import '../../app/theme/melora_shell.dart';
import '../../domain/track.dart';
import '../../domain/track_list.dart';
import '../../domain/user.dart';
import '../../state/catalog_controller.dart';
import '../../state/downloads_controller.dart';
import '../../state/library_controller.dart';
import '../../state/playback_controller.dart';
import '../../state/queue_controller.dart';
import '../../state/session_controller.dart';
import '../../state/toast_controller.dart';
import '../../ui/artwork_image.dart';
import '../../ui/empty_state.dart';
import '../../ui/ghost_button.dart';
import '../../ui/hero_header.dart';
import '../../ui/primary_button.dart';
import '../../ui/strings/app_strings.dart';
import '../../ui/track_row.dart';

/// Construye la `TrackList` de una pantalla de detalle con el contexto del
/// usuario actual ya aplicado.
TrackList buildDetailTrackList(
  WidgetRef ref, {
  required String id,
  required TrackListKind kind,
  required String title,
  String? subtitle,
  String? artworkId,
  required List<String> trackIds,
}) {
  final SessionState session = ref.watch(sessionControllerProvider);
  final LibraryState library = ref.watch(libraryControllerProvider);
  final PlaybackSessionState playback = ref.watch(playbackControllerProvider);
  // Observar el estado del catálogo es lo que hace que la lista se repinte
  // cuando avanza una descarga.
  ref.watch(catalogControllerProvider);

  return ref
      .read(catalogControllerProvider.notifier)
      .buildTrackList(
        id: id,
        kind: kind,
        title: title,
        subtitle: subtitle,
        artworkId: artworkId,
        trackIds: trackIds,
        viewerUserId: session.user?.id ?? '',
        viewerPermissions: session.permissions.isEmpty
            ? rolePermissions[Role.listener]!
            : session.permissions,
        likedTrackIds: library.likedTrackIds,
        nowPlayingTrackId: playback.currentTrackId,
        nowPlayingState: playback.playbackState,
      );
}

/// Cuerpo común de una pantalla de detalle.
class DetailScaffold extends ConsumerWidget {
  const DetailScaffold({
    required this.list,
    required this.heroActions,
    this.statsCard,
    this.extraSections = const <Widget>[],
    this.emptyMessage,
    super.key,
  });

  final TrackList list;
  final List<Widget> heroActions;
  final Widget? statsCard;
  final List<Widget> extraSections;
  final String? emptyMessage;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final PlaybackSessionState playback = ref.watch(playbackControllerProvider);

    return Scaffold(
      body: SafeArea(
        child: CustomScrollView(
          slivers: <Widget>[
            SliverAppBar(
              pinned: true,
              automaticallyImplyLeading: true,
              backgroundColor: Colors.transparent,
              title: Text(list.title),
            ),
            SliverToBoxAdapter(
              child: Padding(
                padding: const EdgeInsets.symmetric(
                  horizontal: AppSpacing.lg,
                ),
                child: HeroHeader(
                  shell: MeloraShell.mobile,
                  title: list.title,
                  subtitle: list.subtitle,
                  artwork: ArtworkImage(
                    artworkId: list.artworkId,
                    fallbackSeed: list.id,
                    fallbackText: list.title,
                    size: AppSpacing.heroHeightMobile,
                  ),
                  actions: heroActions,
                  statsCard: statsCard,
                  downloadSummary: list.summary,
                ),
              ),
            ),
            if (list.items.isEmpty && emptyMessage != null)
              SliverFillRemaining(
                hasScrollBody: false,
                child: Center(
                  child: EmptyState(
                    icon: Icons.music_note_outlined,
                    title: emptyMessage!,
                    shell: MeloraShell.mobile,
                  ),
                ),
              )
            else
              SliverList.builder(
                itemCount: list.items.length,
                itemBuilder: (BuildContext context, int index) {
                  final TrackListItem item = list.items[index];
                  return Padding(
                    padding: const EdgeInsets.symmetric(
                      horizontal: AppSpacing.lg,
                      vertical: AppSpacing.xs,
                    ),
                    child: TrackRow(
                      item: item,
                      isNowPlaying: item.track.id == playback.currentTrackId,
                      onTap: () => _handleTap(context, ref, item),
                      onAction: (TrackAction action) =>
                          handleTrackAction(context, ref, item, action),
                      onLongPress: () => _showActionSheet(context, ref, item),
                    ),
                  );
                },
              ),
            SliverToBoxAdapter(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: extraSections,
              ),
            ),
            const SliverToBoxAdapter(
              child: SizedBox(height: AppSpacing.xxxl),
            ),
          ],
        ),
      ),
    );
  }

  void _handleTap(BuildContext context, WidgetRef ref, TrackListItem item) {
    handleTrackAction(context, ref, item, TrackAction.play);
  }

  void _showActionSheet(
    BuildContext context,
    WidgetRef ref,
    TrackListItem item,
  ) {
    showModalBottomSheet<void>(
      context: context,
      builder: (BuildContext sheetContext) => SafeArea(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: <Widget>[
            for (final TrackAction action in item.availableActions)
              ListTile(
                title: Text(trackActionLabel(action)),
                onTap: () {
                  Navigator.of(sheetContext).pop();
                  handleTrackAction(context, ref, item, action);
                },
              ),
          ],
        ),
      ),
    );
  }
}

/// Ejecuta una acción de pista.
///
/// `D-09`: tocar una pista que no está disponible **no la reproduce**. Pide
/// confirmación para descargarla; si ya se está descargando para este usuario,
/// enseña el progreso y **no crea otra solicitud**.
void handleTrackAction(
  BuildContext context,
  WidgetRef ref,
  TrackListItem item,
  TrackAction action,
) {
  final DownloadsController downloads = ref.read(
    downloadsControllerProvider.notifier,
  );
  final ToastController toast = ref.read(toastControllerProvider.notifier);
  final String trackId = item.track.id;

  switch (action) {
    case TrackAction.play:
      final PlayRequestOutcome outcome = ref
          .read(playbackControllerProvider.notifier)
          .requestPlay(trackId, item.availability);
      switch (outcome) {
        case PlayRequestOutcome.playing:
          break;
        case PlayRequestOutcome.confirmDownload:
          _confirmDownload(context, ref, item);
        case PlayRequestOutcome.showDownloadProgress:
          toast.show(AppStrings.downloadAlreadyInProgress);
      }
    case TrackAction.playNext:
      ref.read(queueControllerProvider.notifier).playNext(trackId);
      toast.show(AppStrings.toastPlayingNext);
    case TrackAction.addToQueue:
      ref.read(queueControllerProvider.notifier).addToQueue(trackId);
      toast.show(AppStrings.toastAddedToQueue);
    case TrackAction.addToPlaylist:
      context.go(Routes.playlistNew);
    case TrackAction.like:
    case TrackAction.unlike:
      ref.read(libraryControllerProvider.notifier).toggleLike(trackId);
    case TrackAction.goToAlbum:
      context.go(Routes.album(item.track.albumId));
    case TrackAction.goToArtist:
      context.go(Routes.artist(item.track.artistId));
    case TrackAction.download:
      downloads.requestDownload(trackId);
      toast.show(AppStrings.downloadRequested);
    case TrackAction.cancelDownload:
      downloads.cancelRequest(trackId);
      toast.show(AppStrings.downloadCancelled);
    case TrackAction.retryDownload:
      downloads.retry(trackId);
      toast.show(AppStrings.downloadRetrying);
    case TrackAction.choosePick:
      context.go(Routes.downloadsPick(trackId));
    case TrackAction.reprioritise:
      toast.show(AppStrings.downloadReprioritiseHint);
  }
}

/// Confirmación antes de descargar una pista que no está en el servidor
/// (`D-09`). Sin esta confirmación, tocar una canción no disponible lanzaría
/// una descarga que el usuario no ha pedido.
void _confirmDownload(
  BuildContext context,
  WidgetRef ref,
  TrackListItem item,
) {
  showDialog<void>(
    context: context,
    builder: (BuildContext dialogContext) => AlertDialog(
      title: const Text(AppStrings.downloadConfirmTitle),
      content: Text(
        AppStrings.downloadConfirmMessage(item.track.title),
      ),
      actions: <Widget>[
        GhostButton(
          label: AppStrings.cancel,
          shell: MeloraShell.mobile,
          onPressed: () => Navigator.of(dialogContext).pop(),
        ),
        PrimaryButton(
          label: AppStrings.downloadConfirmAction,
          shell: MeloraShell.mobile,
          onPressed: () {
            Navigator.of(dialogContext).pop();
            ref
                .read(downloadsControllerProvider.notifier)
                .requestDownload(item.track.id);
            ref
                .read(toastControllerProvider.notifier)
                .show(AppStrings.downloadRequested);
          },
        ),
      ],
    ),
  );
}

/// Etiqueta visible de cada acción. Vive aquí, en un único sitio, para que el
/// menú del móvil y el del escritorio no puedan divergir.
String trackActionLabel(TrackAction action) => switch (action) {
  TrackAction.play => AppStrings.actionPlay,
  TrackAction.playNext => AppStrings.actionPlayNext,
  TrackAction.addToQueue => AppStrings.actionAddToQueue,
  TrackAction.addToPlaylist => AppStrings.actionAddToPlaylist,
  TrackAction.like => AppStrings.actionLike,
  TrackAction.unlike => AppStrings.actionUnlike,
  TrackAction.goToAlbum => AppStrings.actionGoToAlbum,
  TrackAction.goToArtist => AppStrings.actionGoToArtist,
  TrackAction.download => AppStrings.actionDownload,
  TrackAction.cancelDownload => AppStrings.actionCancelDownload,
  TrackAction.retryDownload => AppStrings.actionRetryDownload,
  TrackAction.choosePick => AppStrings.actionChoosePick,
  TrackAction.reprioritise => AppStrings.actionReprioritise,
};

/// Botón "Download all" de una lista.
///
/// `D-82` §7: no reintenta las fallidas, no toca las que esperan selección, y
/// pulsarlo dos veces no duplica nada. Todo eso lo garantiza
/// `DownloadsController.downloadAll`; aquí solo se invoca.
class DownloadAllButton extends ConsumerWidget {
  const DownloadAllButton({required this.list, super.key});

  final TrackList list;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    return GhostButton(
      label: AppStrings.albumDownloadAll,
      shell: MeloraShell.mobile,
      onPressed: () {
        ref
            .read(downloadsControllerProvider.notifier)
            .downloadAll(
              sourceListId: list.id,
              sourceListTitle: list.title,
              items: list.items,
            );
        ref
            .read(toastControllerProvider.notifier)
            .show(AppStrings.downloadAllRequested);
      },
    );
  }
}

/// Botones Play y Shuffle de una lista.
class PlayAndShuffleButtons extends ConsumerWidget {
  const PlayAndShuffleButtons({required this.list, super.key});

  final TrackList list;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: <Widget>[
        PrimaryButton(
          label: AppStrings.albumPlay,
          shell: MeloraShell.mobile,
          onPressed: list.items.isEmpty ? null : () => _play(ref, shuffle: false),
        ),
        const SizedBox(width: AppSpacing.sm),
        GhostButton(
          label: AppStrings.albumShuffle,
          shell: MeloraShell.mobile,
          onPressed: list.items.isEmpty ? null : () => _play(ref, shuffle: true),
        ),
      ],
    );
  }

  void _play(WidgetRef ref, {required bool shuffle}) {
    final List<String> playableIds = <String>[
      for (final TrackListItem item in list.items)
        if (item.availability == Availability.available) item.track.id,
    ];
    if (playableIds.isEmpty) {
      ref
          .read(toastControllerProvider.notifier)
          .show(AppStrings.nothingToPlayYet);
      return;
    }
    ref
        .read(queueControllerProvider.notifier)
        .setQueue(
          playableIds,
          fromLabel: list.title,
          fromRouteTarget: _routeTargetFor(list),
        );
    final PlaybackController playback = ref.read(
      playbackControllerProvider.notifier,
    );
    if (shuffle != ref.read(playbackControllerProvider).shuffle) {
      playback.toggleShuffle();
    }
    playback.playTrack(
      ref.read(queueControllerProvider.notifier).nowPlayingTrackId!,
      fromLabel: list.title,
      fromRouteTarget: _routeTargetFor(list),
    );
  }
}

String _routeTargetFor(TrackList list) => switch (list.kind) {
  TrackListKind.album => Routes.album(list.id),
  TrackListKind.artist => Routes.artist(list.id),
  TrackListKind.mix => Routes.mix(list.id),
  TrackListKind.playlist => Routes.playlist(list.id),
  TrackListKind.liked => Routes.libraryLiked,
  TrackListKind.history => Routes.libraryHistory,
  TrackListKind.searchResults => Routes.search,
  TrackListKind.downloads => Routes.downloads,
  TrackListKind.queue => Routes.queue,
};
