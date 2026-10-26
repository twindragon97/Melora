/// Cola de reproducción del móvil, copiada del prototipo (M:L762-825): fondo
/// teñido con la portada, cabecera con "‹", título y "Clear"; la pista que
/// suena en una tarjeta azul; "Next up" con asas, filas y "✕"; y la tarjeta
/// "Playing from" al pie.
///
/// La cola se puede **reordenar arrastrando el asa**. En el prototipo las asas
/// eran decorativas; aquí funcionan, porque un asa que no arrastra es un
/// control que aparenta hacer algo y no lo hace.
///
/// "Clear" vacía **Next up** pero no detiene lo que está sonando: son dos
/// cosas distintas y mezclarlas sorprendería al usuario.
library;

import 'dart:async';

import 'package:flutter/foundation.dart' show listEquals;
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/theme/app_colors.dart';
import '../../app/theme/app_gradients.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../data/api/library_saves_repository.dart' show maxContainsIds;
import '../../domain/artwork.dart';
import '../../domain/track.dart';
import '../../domain/track_list.dart';
import '../../domain/user.dart';
import '../../domain/user_state.dart';
import '../../state/catalog_controller.dart';
import '../../state/library_saves_controller.dart';
import '../../state/playback_controller.dart';
import '../../state/queue_controller.dart';
import '../../state/session_controller.dart';
import '../../ui/artwork_image.dart';
import '../../ui/empty_state.dart';
import '../../ui/strings/app_strings.dart';
import '../../ui/track_row.dart';
import '../detail/detail_scaffold.dart';

class QueueScreen extends ConsumerStatefulWidget {
  const QueueScreen({super.key});

  @override
  ConsumerState<QueueScreen> createState() => _QueueScreenState();
}

class _QueueScreenState extends ConsumerState<QueueScreen> {
  /// Los ids de la última consulta de «me gusta»: no se repite si la cola
  /// cambia sin que cambien las pistas de «Next up».
  List<String> _lastRefreshedIds = const <String>[];

  @override
  void initState() {
    super.initState();
    // No se puede tocar el estado durante `initState`.
    Future<void>.microtask(_refreshLikedOfUpNext);
  }

  /// Las filas de la cola no traen `user_state`: se pregunta al servidor qué
  /// pistas reales de «Next up» están likeadas (como hace el reproductor con la
  /// que suena). Las del catálogo simulado y las externas no tienen id de
  /// catálogo real y no se preguntan.
  void _refreshLikedOfUpNext() {
    if (!mounted) {
      return;
    }
    final CatalogController catalog = ref.read(
      catalogControllerProvider.notifier,
    );
    final QueueController queue = ref.read(queueControllerProvider.notifier);
    final List<String> ids = <String>[
      for (final String id in queue.upNextTrackIds)
        if (catalog.trackById(id) == null &&
            !(queue.trackForTrackId(id)?.isExternal ?? true))
          id,
    ].take(maxContainsIds).toList(growable: false);
    if (ids.isEmpty || listEquals(ids, _lastRefreshedIds)) {
      return;
    }
    _lastRefreshedIds = ids;
    unawaited(
      ref.read(librarySavesControllerProvider.notifier).refreshLiked(ids),
    );
  }

  @override
  Widget build(BuildContext context) {
    ref.listen<QueueState>(
      queueControllerProvider,
      (QueueState? previous, QueueState next) => _refreshLikedOfUpNext(),
    );
    final QueueState queue = ref.watch(queueControllerProvider);
    final QueueController controller = ref.read(
      queueControllerProvider.notifier,
    );
    final PlaybackSessionState playback = ref.watch(playbackControllerProvider);
    final CatalogController catalog = ref.read(
      catalogControllerProvider.notifier,
    );

    final String? nowPlayingId = controller.nowPlayingTrackId;
    // `QueueController` lleva su propia lista de ids, independiente de
    // `PlaybackController`; solo cuando los dos coinciden en qué pista suena
    // es seguro usar la `Track` que `playback` ya trae a mano, porque una
    // pista real del servidor nunca está en el catálogo simulado de M0
    // (D-122, mismo criterio que el mini-player móvil).
    final Track? nowPlaying = nowPlayingId == null
        ? null
        : (nowPlayingId == playback.currentTrackId ? playback.track : null) ??
              catalog.trackById(nowPlayingId);
    final Artwork? nowPlayingArtwork = catalog.artworkOf(nowPlaying?.artworkId);
    final List<TrackListItem> upNext = _upNextItems(
      ref,
      controller.upNextTrackIds,
    );
    // Los índices de "Next up" están desplazados respecto a la cola completa:
    // la posición 0 de Next up es la siguiente a la que suena.
    final int offset = queue.currentIndex + 1;
    final Color tint = AppGradients.coverTint(
      nowPlayingArtwork?.placeholderGradient,
    );

    return Scaffold(
      backgroundColor: AppColors.app,
      body: DecoratedBox(
        decoration: BoxDecoration(
          gradient: LinearGradient(
            begin: Alignment.topCenter,
            end: Alignment.bottomCenter,
            colors: <Color>[tint.withValues(alpha: 0.35), AppColors.app],
            stops: const <double>[0, 0.45],
          ),
        ),
        child: SafeArea(
          child: Column(
            children: <Widget>[
              _Header(
                onClear: controller.upNextTrackIds.isEmpty
                    ? null
                    : controller.clear,
              ),
              Expanded(
                child: nowPlaying == null && upNext.isEmpty
                    ? const EmptyState(
                        icon: Icons.queue_music_outlined,
                        title: AppStrings.queueEmpty,
                        shell: MeloraShell.mobile,
                      )
                    : CustomScrollView(
                        slivers: <Widget>[
                          if (nowPlaying != null)
                            SliverPadding(
                              padding: const EdgeInsets.fromLTRB(20, 0, 20, 22),
                              sliver: SliverToBoxAdapter(
                                child: _NowPlayingCard(
                                  track: nowPlaying,
                                  artwork: nowPlayingArtwork,
                                  playback: playback,
                                ),
                              ),
                            ),
                          SliverPadding(
                            padding: const EdgeInsets.fromLTRB(20, 0, 20, 8),
                            sliver: SliverToBoxAdapter(
                              child: Row(
                                crossAxisAlignment: CrossAxisAlignment.baseline,
                                textBaseline: TextBaseline.alphabetic,
                                children: <Widget>[
                                  const Expanded(
                                    child: _Overline(AppStrings.queueNextUp),
                                  ),
                                  Text(
                                    AppStrings.queueMeta(
                                      upNext.length,
                                      queue.playingFromLabel,
                                    ),
                                    style: AppTypography.chip.copyWith(
                                      fontSize: 12,
                                      color: AppColors.textFaint,
                                    ),
                                  ),
                                ],
                              ),
                            ),
                          ),
                          if (upNext.isEmpty)
                            const SliverPadding(
                              padding: EdgeInsets.symmetric(horizontal: 20),
                              sliver: SliverToBoxAdapter(child: _EmptyNext()),
                            )
                          else
                            SliverPadding(
                              padding: const EdgeInsets.symmetric(
                                horizontal: 20,
                              ),
                              sliver: SliverReorderableList(
                                itemCount: upNext.length,
                                onReorder: (int oldIndex, int newIndex) =>
                                    controller.reorder(
                                      oldIndex + offset,
                                      newIndex + offset,
                                    ),
                                itemBuilder: (BuildContext context, int index) {
                                  final TrackListItem item = upNext[index];
                                  return _QueueEntry(
                                    key: ValueKey<String>(
                                      '${item.track.id}-$index',
                                    ),
                                    index: index,
                                    item: item,
                                    onRemove: () =>
                                        controller.removeAt(offset + index),
                                    onTap: () {
                                      controller.jumpTo(offset + index);
                                      final String? next =
                                          controller.nowPlayingTrackId;
                                      if (next != null) {
                                        // `item.track` viene de
                                        // `buildTrackListItems` contra el
                                        // catálogo simulado de M0, que nunca
                                        // trae `assetId`:
                                        // `controller.trackForTrackId` es la
                                        // única fuente que sí puede conocer
                                        // la pista real (alimentada por
                                        // `playList`/`handleTrackAction`).
                                        final Track? nextTrack = controller
                                            .trackForTrackId(next);
                                        final PlaybackController
                                        playbackController = ref.read(
                                          playbackControllerProvider.notifier,
                                        );
                                        playbackController.playTrack(
                                          next,
                                          track: nextTrack,
                                          context: ref
                                              .read(playbackControllerProvider)
                                              .playbackContext,
                                        );
                                        // Toda esta pulsación es un gesto
                                        // explícito del usuario, igual que
                                        // `previous()`: siempre puede pedir
                                        // audio real si lo hay.
                                        playbackController
                                            .startRealAudioIfAvailable(
                                              nextTrack,
                                            );
                                      }
                                    },
                                  );
                                },
                              ),
                            ),
                          if (queue.playingFromLabel != null)
                            SliverPadding(
                              padding: const EdgeInsets.fromLTRB(
                                20,
                                22,
                                20,
                                30,
                              ),
                              sliver: SliverToBoxAdapter(
                                child: _PlayingFromCard(
                                  label: queue.playingFromLabel!,
                                  routeTarget: queue.playingFromRouteTarget,
                                ),
                              ),
                            ),
                        ],
                      ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  /// Construye una fila por cada id de "Next up", **sin saltarse ninguno**:
  /// el reordenado y el borrado (`controller.reorder`/`removeAt(offset +
  /// index)`) asumen que la posición `index` de esta lista es la misma
  /// posición `index` de `controller.upNextTrackIds`, así que perder un id
  /// por el camino desalinearía esos índices, no solo dejaría un hueco
  /// visual.
  ///
  /// `CatalogController.buildTrackListItems` descarta en silencio cualquier
  /// id que no conozca, y una pista real del servidor nunca está en el
  /// catálogo simulado de M0 (D-136, mismo motivo que `nowPlaying`, arriba).
  /// Por eso no se le pasa la cola entera: se le pide solo lo que sí conoce,
  /// y lo que falta se construye aquí con lo que la cola ya sabe de esa
  /// pista (`QueueController.trackForTrackId`, alimentada por
  /// `playList`/`handleTrackAction` al encolarla).
  List<TrackListItem> _upNextItems(WidgetRef ref, List<String> trackIds) {
    final SessionState session = ref.watch(sessionControllerProvider);
    final PlaybackSessionState playback = ref.watch(playbackControllerProvider);
    ref.watch(catalogControllerProvider);
    final CatalogController catalog = ref.read(
      catalogControllerProvider.notifier,
    );
    final QueueController queue = ref.read(queueControllerProvider.notifier);
    final Map<String, bool> likedOverrides = ref.watch(
      librarySavesControllerProvider.select(
        (LibrarySavesState saves) => saves.likedOverrides,
      ),
    );
    final bool canManageLibrary = session.permissions.contains(
      Permission.libraryManageOwn,
    );

    final List<String> knownToCatalog = <String>[
      for (final String id in trackIds)
        if (catalog.trackById(id) != null) id,
    ];
    final Map<String, TrackListItem> knownItemsById = <String, TrackListItem>{
      for (final TrackListItem item in catalog.buildTrackListItems(
        trackIds: knownToCatalog,
        viewerUserId: session.user?.id ?? '',
        viewerPermissions: session.permissions,
        nowPlayingTrackId: playback.currentTrackId,
        nowPlayingState: playback.playbackState,
      ))
        item.track.id: item,
    };

    return <TrackListItem?>[
      for (final String id in trackIds)
        knownItemsById[id] ??
            _fallbackTrackListItem(
              trackId: id,
              track: queue.trackForTrackId(id),
              playback: playback,
              isLiked: likedOverrides[id] ?? false,
              canLike: canManageLibrary,
            ),
    ].whereType<TrackListItem>().toList(growable: false);
  }

  /// Fila mínima para una pista que el catálogo simulado no conoce. No
  /// inventa disponibilidad de descarga ni acciones de descarga/edición: ya
  /// está en la cola, así que cuenta como `available`, y las acciones que sí
  /// podrían aplicar (me gusta, añadir a playlist...) quedan fuera de
  /// alcance de este arreglo en vez de arriesgar una que no esté probada
  /// para una pista real. `null` solo si ni el catálogo ni la cola conocen
  /// la pista -- no debería pasar con las vías de encolado actuales
  /// (`playList`/`handleTrackAction` siempre dan la `Track`), pero no hay
  /// nada seguro que pintar sin ella.
  TrackListItem? _fallbackTrackListItem({
    required String trackId,
    required Track? track,
    required PlaybackSessionState playback,
    required bool isLiked,
    required bool canLike,
  }) {
    if (track == null) {
      return null;
    }
    return TrackListItem(
      track: track,
      availability: Availability.available,
      playbackState: trackId == playback.currentTrackId
          ? playback.playbackState
          : PlaybackState.idle,
      duration: track.duration,
      availableActions: <TrackAction>[
        // La pista es real (no del catálogo simulado): se puede likear si el
        // usuario gestiona su biblioteca y no es una externa sin id de catálogo.
        if (canLike && !track.isExternal)
          isLiked ? TrackAction.unlike : TrackAction.like,
      ],
      userState: TrackUserState(isLiked: isLiked),
    );
  }
}

/// Cabecera (M:L764-768): "‹" de 40 px, título 20/800 y "Clear".
class _Header extends StatelessWidget {
  const _Header({required this.onClear});

  final VoidCallback? onClear;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.fromLTRB(20, 10, 20, 14),
      child: Row(
        children: <Widget>[
          Semantics(
            button: true,
            label: MaterialLocalizations.of(context).backButtonTooltip,
            child: GestureDetector(
              onTap: () => context.pop(),
              child: Container(
                width: 40,
                height: 40,
                decoration: const BoxDecoration(
                  color: AppColors.ghostFillStrong,
                  shape: BoxShape.circle,
                ),
                child: const Icon(
                  Icons.chevron_left_rounded,
                  color: AppColors.textPrimary,
                ),
              ),
            ),
          ),
          const SizedBox(width: 12),
          Expanded(
            child: Text(
              AppStrings.playerQueue,
              style: AppTypography.pageTitle.copyWith(
                fontSize: 20,
                letterSpacing: -0.7,
              ),
            ),
          ),
          if (onClear != null)
            _SmallPill(label: AppStrings.queueClear, onTap: onClear!),
        ],
      ),
    );
  }
}

/// Píldora gris de 36 px ("Clear", "Open").
class _SmallPill extends StatelessWidget {
  const _SmallPill({required this.label, required this.onTap});

  final String label;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return GestureDetector(
      onTap: onTap,
      child: Container(
        height: 36,
        padding: const EdgeInsets.symmetric(horizontal: 14),
        alignment: Alignment.center,
        decoration: BoxDecoration(
          color: AppColors.ghostFill,
          borderRadius: BorderRadius.circular(99),
        ),
        child: Text(
          label,
          style: AppTypography.buttonSmall.copyWith(
            fontSize: 12,
            color: AppColors.textSecondary,
          ),
        ),
      ),
    );
  }
}

class _Overline extends StatelessWidget {
  const _Overline(this.text);

  final String text;

  @override
  Widget build(BuildContext context) {
    return Text(
      text.toUpperCase(),
      style: AppTypography.overline.copyWith(color: AppColors.textFaint),
    );
  }
}

/// Tarjeta azul de lo que suena (M:L770-783).
class _NowPlayingCard extends StatelessWidget {
  const _NowPlayingCard({
    required this.track,
    required this.artwork,
    required this.playback,
  });

  final Track track;
  final Artwork? artwork;
  final PlaybackSessionState playback;

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        const _Overline(AppStrings.queueNowPlaying),
        const SizedBox(height: 8),
        Container(
          padding: const EdgeInsets.all(11),
          decoration: BoxDecoration(
            color: AppColors.tint(AppColors.blue, 0.1),
            borderRadius: BorderRadius.circular(16),
            border: Border.all(color: AppColors.tint(AppColors.blue, 0.25)),
          ),
          child: Row(
            children: <Widget>[
              if (artwork == null)
                ArtworkImage.server(
                  artworkId: track.artworkId,
                  fallbackText: track.artworkFallbackText,
                  radius: BorderRadius.circular(12),
                  gloss: CoverGloss.none,
                  nowPlaying: true,
                  isPlaying: playback.playbackState == PlaybackState.playing,
                )
              else
                ArtworkImage(
                  artwork: artwork,
                  fallbackText: track.artworkFallbackText,
                  radius: BorderRadius.circular(12),
                  gloss: CoverGloss.none,
                  nowPlaying: true,
                  isPlaying: playback.playbackState == PlaybackState.playing,
                ),
              const SizedBox(width: 13),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: <Widget>[
                    Text(
                      track.title,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: AppTypography.listTitle.copyWith(
                        fontWeight: FontWeight.w700,
                        color: AppColors.blueLight,
                      ),
                    ),
                    const SizedBox(height: 3),
                    Text(track.artistName, style: AppTypography.rowSubtitle),
                  ],
                ),
              ),
              Text(
                '${AppStrings.trackDurationLabel(playback.position)} / '
                '${AppStrings.trackDurationLabel(track.duration)}',
                style: AppTypography.rowTrailing,
              ),
            ],
          ),
        ),
      ],
    );
  }
}

/// "Next up" vacío (M:L791-796): caja discontinua con título y explicación.
class _EmptyNext extends StatelessWidget {
  const _EmptyNext();

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 18, vertical: 26),
      decoration: BoxDecoration(
        color: AppColors.surface,
        borderRadius: BorderRadius.circular(18),
        border: Border.all(color: const Color(0x1FFFFFFF)),
      ),
      child: Column(
        children: <Widget>[
          Text(
            AppStrings.queueNothingNext,
            style: AppTypography.listTitle.copyWith(
              fontWeight: FontWeight.w700,
            ),
          ),
          const SizedBox(height: 9),
          ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 230),
            child: const Text(
              AppStrings.queueNothingNextSub,
              textAlign: TextAlign.center,
              style: AppTypography.caption,
            ),
          ),
        ],
      ),
    );
  }
}

/// Fila de "Next up" (M:L797-808): asa de tres rayas, la fila de pista y "✕".
class _QueueEntry extends ConsumerWidget {
  const _QueueEntry({
    required this.index,
    required this.item,
    required this.onRemove,
    required this.onTap,
    super.key,
  });

  final int index;
  final TrackListItem item;
  final VoidCallback onRemove;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    return Material(
      type: MaterialType.transparency,
      child: Row(
        children: <Widget>[
          ReorderableDragStartListener(
            index: index,
            child: const SizedBox(
              width: 20,
              height: 48,
              child: Column(
                mainAxisAlignment: MainAxisAlignment.center,
                children: <Widget>[
                  _GripLine(),
                  SizedBox(height: 3),
                  _GripLine(),
                  SizedBox(height: 3),
                  _GripLine(),
                ],
              ),
            ),
          ),
          const SizedBox(width: 11),
          Expanded(
            child: TrackRow(
              item: item,
              isNowPlaying: false,
              onTap: onTap,
              onAction: (TrackAction action) =>
                  handleTrackAction(context, ref, item, action),
              onLongPress: () => showTrackActionSheet(context, ref, item),
            ),
          ),
          const SizedBox(width: 11),
          Semantics(
            button: true,
            label: AppStrings.queueRemove,
            child: GestureDetector(
              onTap: onRemove,
              child: Container(
                width: 36,
                height: 36,
                decoration: const BoxDecoration(
                  color: AppColors.ghostFill,
                  shape: BoxShape.circle,
                ),
                child: const Icon(
                  Icons.close_rounded,
                  size: 15,
                  color: AppColors.textMuted,
                ),
              ),
            ),
          ),
        ],
      ),
    );
  }
}

class _GripLine extends StatelessWidget {
  const _GripLine();

  @override
  Widget build(BuildContext context) {
    return Container(
      width: 12,
      height: 2,
      decoration: BoxDecoration(
        color: const Color(0xFF4E5372),
        borderRadius: BorderRadius.circular(2),
      ),
    );
  }
}

/// Tarjeta "Playing from" (M:L811-822).
class _PlayingFromCard extends StatelessWidget {
  const _PlayingFromCard({required this.label, required this.routeTarget});

  final String label;
  final String? routeTarget;

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        const _Overline(AppStrings.queuePlayingFrom),
        const SizedBox(height: 8),
        Container(
          padding: const EdgeInsets.all(12),
          decoration: BoxDecoration(
            color: AppColors.surface,
            borderRadius: BorderRadius.circular(16),
            border: Border.all(color: AppColors.cardBorder),
          ),
          child: Row(
            children: <Widget>[
              Container(
                width: 44,
                height: 44,
                alignment: Alignment.center,
                decoration: BoxDecoration(
                  gradient: AppGradients.queueSource,
                  borderRadius: BorderRadius.circular(12),
                ),
                child: Text(
                  _initialsOf(label),
                  style: AppTypography.coverInitials.copyWith(fontSize: 14),
                ),
              ),
              const SizedBox(width: 12),
              Expanded(
                child: Text(
                  label,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: AppTypography.listTitle.copyWith(
                    fontSize: 14,
                    fontWeight: FontWeight.w700,
                  ),
                ),
              ),
              if (routeTarget != null)
                _SmallPill(
                  label: AppStrings.queueOpen,
                  onTap: () => context.go(routeTarget!),
                ),
            ],
          ),
        ),
      ],
    );
  }

  static String _initialsOf(String text) {
    final List<String> words = text
        .split(RegExp(r'\s+'))
        .where((String w) => w.isNotEmpty)
        .toList();
    return words.take(2).map((String w) => w[0].toUpperCase()).join();
  }
}
