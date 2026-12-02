/// Plantilla de las pantallas de detalle —álbum, artista, playlist y mix—,
/// copiada del prototipo (`isDetail`, M:L323-394).
///
/// Anatomía: hero teñido con el color de la portada, botón atrás redondo,
/// portada de 128 px, rótulo en mayúsculas, título y meta; debajo, Play ancho
/// con degradado y los botones cuadrados de 50 px; una tarjeta de estado con
/// chips cuando hay pistas que no están en el servidor; la lista de pistas; y
/// las secciones extra de cada tipo.
///
/// Regla que este fichero hace cumplir por construcción: **las filas vienen ya
/// construidas por `CatalogController`**, con la disponibilidad proyectada por
/// usuario (`D-83`) y las acciones derivadas del estado y los permisos
/// (`D-82` §15). Ninguna pantalla de detalle vuelve a decidir nada de eso.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/layout_resolver.dart';
import '../../app/routing/navigate.dart';
import '../../app/routing/routes.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_gradients.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../data/api/downloads_repository.dart';
import '../../domain/playback_context.dart';
import '../../data/api/downloads_responses.dart';
import '../../domain/artwork.dart';
import '../../data/api/playlists_repository.dart';
import '../../domain/track.dart';
import '../../domain/track_list.dart';
import '../../mock/mock_catalog.dart' as mock_catalog;
import '../../state/catalog_controller.dart';
import '../../state/download_sync_store.dart';
import '../../state/external_album_live_rows.dart'
    show catalogDownloadRequestedProvider;
import '../../state/library_saves_controller.dart';
import '../../state/liked_songs_controller.dart';
import '../../state/playlists_controller.dart';
import '../../state/playback_controller.dart';
import '../../state/queue_controller.dart';
import '../../state/session_controller.dart';
import '../../state/toast_controller.dart';
import '../../domain/server_artwork.dart';
import '../../ui/artwork_image.dart';
import '../../ui/playlist_cover.dart';
import '../../ui/button_size.dart';
import '../../ui/empty_state.dart';
import '../../ui/melora_sheet.dart';
import '../../ui/primary_button.dart';
import '../../ui/strings/app_strings.dart';
import '../../ui/track_row.dart';
import '../common/page_layout.dart';
import '../downloads/needs_pick_screen.dart';
import '../downloads/download_row_overlay.dart' show rotatableStoreRowOf;
import '../downloads/queue_rotation.dart';
import '../../ui/rotation_highlight.dart';
import '../../state/needs_pick_controller.dart';
import '../search/external_track_item.dart';
import 'bulk_download_action.dart';
import 'detail_desktop.dart';
import 'go_to_radio.dart';
import 'playlist_sort_bar.dart';
import 'unresolved_playlist_rows.dart';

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
  final PlaybackSessionState playback = ref.watch(playbackControllerProvider);
  // Observar el catálogo es lo que hace que la lista se repinte cuando avanza
  // una descarga.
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
        viewerPermissions: session.permissions,
        nowPlayingTrackId: playback.currentTrackId,
        nowPlayingState: playback.playbackState,
      );
}

/// Botón cuadrado de 50 px del hero (M:L341-342): Shuffle, Download all y las
/// acciones que añadieron las decisiones (guardar álbum, seguir, editar…).
class HeroSquareButton extends ConsumerWidget {
  const HeroSquareButton({
    required this.icon,
    required this.tooltip,
    required this.onPressed,
    this.active = false,
    this.disabledReason,
    this.busy = false,
    super.key,
  });

  final IconData icon;
  final String tooltip;
  final VoidCallback? onPressed;

  /// Hay una petición en vuelo: el icono pasa a ser [BusyGlyph], que no se
  /// parece a una pausa ni a un fallo.
  final bool busy;

  /// Resalta el botón cuando su estado está activo (álbum guardado, artista
  /// seguido).
  final bool active;

  /// Si está deshabilitado, el motivo aparece al tocarlo (§1.4).
  final String? disabledReason;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final bool enabled = onPressed != null;
    if (ref.watch(meloraShellProvider) == MeloraShell.desktop) {
      return DesktopHeroButton(
        icon: icon,
        label: tooltip,
        onPressed: onPressed,
        active: active,
        disabledReason: disabledReason,
        busy: busy,
      );
    }
    return Tooltip(
      message: enabled ? tooltip : (disabledReason ?? tooltip),
      triggerMode: enabled
          ? TooltipTriggerMode.longPress
          : TooltipTriggerMode.tap,
      child: Semantics(
        button: true,
        enabled: enabled,
        label: tooltip,
        child: GestureDetector(
          onTap: onPressed,
          child: Container(
            width: 50,
            height: 50,
            alignment: Alignment.center,
            decoration: BoxDecoration(
              color: active
                  ? AppColors.tint(AppColors.blue, 0.16)
                  : AppColors.ghostFillStrong,
              borderRadius: BorderRadius.circular(15),
              border: Border.all(
                color: active
                    ? AppColors.tint(AppColors.blue, 0.5)
                    : AppColors.ghostBorder,
              ),
            ),
            child: busy
                ? BusyGlyph(size: 20, color: AppColors.blueLight)
                : Icon(
                    icon,
                    size: 20,
                    color: !enabled
                        ? AppColors.textDisabled
                        : active
                        ? AppColors.blueLight
                        : AppColors.textPrimary,
                  ),
          ),
        ),
      ),
    );
  }
}

/// Indicador de «esperando al servidor» de un botón: rueda que gira, o, con
/// `disableAnimations` o `reduceMotion`, un reloj de arena quieto (nunca una
/// pausa ni un aspa).
class BusyGlyph extends StatelessWidget {
  const BusyGlyph({required this.size, required this.color, super.key});

  final double size;
  final Color color;

  @override
  Widget build(BuildContext context) {
    final bool reduceMotion =
        MediaQuery.disableAnimationsOf(context) ||
        View.of(context).platformDispatcher.accessibilityFeatures.reduceMotion;
    if (reduceMotion) {
      return Icon(Icons.hourglass_top_rounded, size: size, color: color);
    }
    return SizedBox(
      width: size,
      height: size,
      child: CircularProgressIndicator(strokeWidth: 2, color: color),
    );
  }
}

/// Lo que se pinta cuando la lista no tiene filas. Con [isBusy] es una espera
/// anunciada como región viva: no se parece a un vacío ni a un fallo.
class DetailEmptyBody extends StatelessWidget {
  const DetailEmptyBody({
    required this.message,
    required this.isBusy,
    required this.shell,
    super.key,
  });

  final String message;
  final bool isBusy;
  final MeloraShell shell;

  @override
  Widget build(BuildContext context) {
    if (!isBusy) {
      return EmptyState(
        icon: Icons.music_note_outlined,
        title: message,
        shell: shell,
      );
    }
    return Semantics(
      liveRegion: true,
      label: message,
      child: ExcludeSemantics(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: <Widget>[
            BusyGlyph(size: 28, color: AppColors.blueLight),
            const SizedBox(height: 14),
            Text(
              message,
              textAlign: TextAlign.center,
              style: AppTypography.listTitle.copyWith(
                color: AppColors.textSecondary,
              ),
            ),
          ],
        ),
      ),
    );
  }
}

/// Cuerpo común de una pantalla de detalle.
class DetailScaffold extends ConsumerWidget {
  const DetailScaffold({
    required this.list,
    required this.kicker,
    required this.meta,
    this.coverArtwork,
    this.coverArtworkId,
    this.coverTiles,
    this.coverGradientKey,
    this.coverInitials,
    this.circleCover = false,
    this.extraButtons = const <Widget>[],
    this.extraSections = const <Widget>[],
    this.leadingSections = const <Widget>[],
    this.emptyMessage,
    this.emptyIsBusy = false,
    this.rowSubtitle,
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

  /// Bajo el meta del hero (la marca de origen de una playlist importada).
  final Widget? metaExtra;

  /// Filas sin pista de una playlist importada, con su sitio (m20 §4.4).
  final List<UnresolvedRowSlot> unresolvedSlots;
  final ValueChanged<UnresolvedPlaylistItem>? onPickUnresolved;
  final ValueChanged<UnresolvedPlaylistItem>? onRemoveUnresolved;

  final TrackList list;

  /// Sólo escritorio (M9 C11): si no es null, las filas se arrastran y esto
  /// recibe el `onReorder` de Flutter. Sólo la playlist propia en orden
  /// guardado lo pasa; el resto de listas no se reordenan.
  final ReorderCallback? onReorderRows;

  /// La nota de la tarjeta de estado (U1). Una playlist la oculta.
  final bool showPriorityNote;

  /// Clave de cada fila, en el orden de [list]. Una playlist puede repetir la
  /// pista (D-175), así que la identidad de la fila es el `itemId`, no la pista.
  final List<Key>? rowKeys;

  /// Playlist cuyo orden de vista se puede cambiar (D-176): enseña el selector
  /// y, en escritorio, activa los clics en la cabecera de la tabla.
  final String? viewSortPlaylistId;

  /// M8 C1: origen tipado de las reproducciones que arranque esta pantalla
  /// (álbum, artista o género del catálogo). Por defecto `other`.
  final PlaybackContext playbackContext;

  /// Ruta a la que apunta «Playing from» al reproducir con Play; null la deriva
  /// de `list.kind`. La necesita el álbum externo, cuyo id es un `browse_id`
  /// que `albumRoute` no sabe abrir. M10 v2 C7 añadirá aquí el contexto
  /// `external_album`.
  final String? playFromRouteTarget;

  /// Sin Play, Shuffle ni Download all: los géneros y la página externa de
  /// artista no tienen lista propia que reproducir.
  final bool showPlaybackButtons;

  /// M7 C10: ids de pistas del proveedor, que no existen en el servidor. Su
  /// fila se pinta sin toque ni menú; su único botón es el Download del
  /// proveedor (`requestExternalDownload`).
  final Set<String> inertTrackIds;

  /// "ALBUM", "ARTIST", "PLAYLIST" (M:L334).
  final String kicker;

  /// Línea de datos bajo el título: artista, año, número de canciones.
  final String meta;

  final Artwork? coverArtwork;

  /// Carátula del servidor: si viene, la portada se pinta con
  /// `ArtworkImage.server` y [coverArtwork] solo aporta el degradado.
  final String? coverArtworkId;

  /// M28: ids de las teselas de una playlist (0, 1 o 4). Si no es null, la
  /// portada es un `PlaylistCover` y [coverArtworkId] se ignora.
  final List<String>? coverTiles;
  final String? coverGradientKey;
  final String? coverInitials;

  /// Portada circular, la de un artista (M:L1171, `radius: '50%'`).
  final bool circleCover;

  /// Botones cuadrados que se añaden tras Shuffle y Download all.
  final List<Widget> extraButtons;

  /// Secciones antes de la lista de pistas (p. ej. «On your server» de la
  /// página externa de artista, que va antes de Top songs).
  final List<Widget> leadingSections;

  final List<Widget> extraSections;
  final String? emptyMessage;

  /// [emptyMessage] es una espera (una radio llenándose), no un vacío: lleva
  /// [BusyGlyph] en lugar del icono de nota.
  final bool emptyIsBusy;

  /// Segunda línea de cada fila; por defecto, el artista.
  final String Function(Track track)? rowSubtitle;

  /// M6 §6.3: opción aditiva, apagada por defecto -- solo la activan las
  /// pantallas del catálogo real (`features/catalog/`). Ver
  /// `track_row.dart shouldShowDisabledDownloadScaffold`.
  final bool showDisabledDownloadScaffold;

  /// Fila del proveedor: su Download va por [requestExternalDownload], nunca
  /// por [handleTrackAction]. Sin toque ni menú: no hay pista que reproducir.
  Widget _externalRow(BuildContext context, WidgetRef ref, TrackListItem item) {
    final TrackListItem shown = watchExternalItem(ref, item);
    return RotationHighlight(
      highlightKey: item.track.id,
      borderRadius: 14,
      child: TrackRow(
        item: shown,
        isNowPlaying: false,
        subtitle: rowSubtitle?.call(item.track),
        onTap: externalRowTapHandler(context, ref, shown),
        onAction: (TrackAction action) {
          handleExternalAction(context, ref, shown, action);
        },
      ),
    );
  }

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    if (ref.watch(meloraShellProvider) == MeloraShell.desktop) {
      return DesktopDetailView(
        list: list,
        kicker: kicker,
        meta: meta,
        coverArtwork: coverArtwork,
        coverArtworkId: coverArtworkId,
        coverTiles: coverTiles,
        coverGradientKey: coverGradientKey,
        coverInitials: coverInitials,
        circleCover: circleCover,
        extraButtons: extraButtons,
        extraSections: extraSections,
        leadingSections: leadingSections,
        emptyMessage: emptyMessage,
        emptyIsBusy: emptyIsBusy,
        showDisabledDownloadScaffold: showDisabledDownloadScaffold,
        showPlaybackButtons: showPlaybackButtons,
        inertTrackIds: inertTrackIds,
        playbackContext: playbackContext,
        playFromRouteTarget: playFromRouteTarget,
        showPriorityNote: showPriorityNote,
        rowKeys: rowKeys,
        viewSortPlaylistId: viewSortPlaylistId,
        onReorderRows: onReorderRows,
        metaExtra: metaExtra,
        unresolvedSlots: unresolvedSlots,
        onPickUnresolved: onPickUnresolved,
        onRemoveUnresolved: onRemoveUnresolved,
      );
    }
    final PlaybackSessionState playback = ref.watch(playbackControllerProvider);
    final String gradientKey =
        coverGradientKey ?? coverArtwork?.placeholderGradient ?? 'mix';
    final double topInset = MediaQuery.paddingOf(context).top;

    return Scaffold(
      backgroundColor: AppColors.app,
      body: ListView(
        padding: const EdgeInsets.only(bottom: pageBottomGap),
        children: <Widget>[
          _Hero(
            topInset: topInset,
            tint: AppGradients.coverTint(gradientKey),
            cover: coverTiles != null
                ? PlaylistCover(
                    tiles: coverTiles!,
                    fallbackLabel: list.title,
                    gradientKey: coverGradientKey,
                    size: 128,
                    radius: BorderRadius.circular(18),
                    initialsFontSize: 36,
                  )
                : coverArtworkId == null
                ? ArtworkImage(
                    artwork: coverArtwork,
                    gradientKey: coverGradientKey,
                    initials: coverInitials,
                    fallbackText: list.title,
                    size: 128,
                    radius: BorderRadius.circular(18),
                    circle: circleCover,
                    initialsFontSize: 36,
                  )
                : ArtworkImage.server(
                    artworkId: coverArtworkId!,
                    gradientKey: coverGradientKey,
                    initials: coverInitials,
                    fallbackText: list.title,
                    size: 128,
                    radius: BorderRadius.circular(18),
                    circle: circleCover,
                    initialsFontSize: 36,
                  ),
            kicker: kicker,
            title: list.title,
            meta: meta,
            metaExtra: metaExtra,
            buttons: <Widget>[
              if (showPlaybackButtons) ...<Widget>[
                Expanded(
                  child: PlayButton(
                    list: list,
                    playbackContext: playbackContext,
                    fromRouteTarget: playFromRouteTarget,
                  ),
                ),
                const SizedBox(width: 10),
                // Interruptor, no acción: es el mismo aleatorio del
                // reproductor y decide en qué orden suena "Play".
                HeroSquareButton(
                  icon: Icons.shuffle_rounded,
                  tooltip: AppStrings.albumShuffle,
                  active: ref.watch(playbackControllerProvider).shuffle,
                  onPressed: () => ref
                      .read(playbackControllerProvider.notifier)
                      .toggleShuffle(),
                ),
                // Sin nada que pedir (todo en el servidor, o solo pistas que
                // esperan elección o reintento) el botón no aparece.
                if (showsBulkDownloadButton(ref, list)) ...<Widget>[
                  const SizedBox(width: 10),
                  BulkDownloadButton(list: list),
                ],
              ],
              for (final Widget button in extraButtons) ...<Widget>[
                const SizedBox(width: 10),
                button,
              ],
            ],
          ),
          if (list.summary.available < list.summary.total) ...<Widget>[
            const SizedBox(height: 20),
            _StatusCard(list: list, showPriorityNote: showPriorityNote),
          ],
          const SizedBox(height: 20),
          for (final Widget section in leadingSections) ...<Widget>[
            section,
            const SizedBox(height: 20),
          ],
          if (list.items.isEmpty &&
              unresolvedSlots.isEmpty &&
              emptyMessage != null)
            Padding(
              padding: const EdgeInsets.only(top: 36),
              child: DetailEmptyBody(
                message: emptyMessage!,
                isBusy: emptyIsBusy,
                shell: MeloraShell.mobile,
              ),
            )
          else
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: pageSideGap),
              child: Column(
                children: <Widget>[
                  if (viewSortPlaylistId != null)
                    PlaylistSortBar(playlistId: viewSortPlaylistId!),
                  for (final MergedRow merged in mergeRows(
                    list.items.length,
                    unresolvedSlots,
                  ))
                    if (merged.unresolved case final UnresolvedPlaylistItem gap)
                      Padding(
                        key: ValueKey<String>('unresolved-${gap.itemId}'),
                        padding: const EdgeInsets.only(bottom: 2),
                        child: UnresolvedPlaylistRow(
                          item: gap,
                          shell: MeloraShell.mobile,
                          onPick: () => onPickUnresolved?.call(gap),
                          onRemove: onRemoveUnresolved == null
                              ? null
                              : () => onRemoveUnresolved!(gap),
                        ),
                      )
                    else
                      Builder(
                        key: rowKeys?[merged.trackIndex!],
                        builder: (BuildContext _) {
                          final TrackListItem item =
                              list.items[merged.trackIndex!];
                          return Padding(
                            padding: const EdgeInsets.only(bottom: 2),
                            child: inertTrackIds.contains(item.track.id)
                                ? _externalRow(context, ref, item)
                                : RotationHighlight(
                                    highlightKey: item.track.id,
                                    borderRadius: 14,
                                    child: TrackRow(
                                      item: item,
                                      isNowPlaying:
                                          item.track.id ==
                                          playback.currentTrackId,
                                      isPlaying: playback.isPlayingTrackId(
                                        item.track.id,
                                      ),
                                      subtitle: rowSubtitle?.call(item.track),
                                      showDisabledDownloadScaffold:
                                          showDisabledDownloadScaffold,
                                      onTap: () => handleTrackAction(
                                        context,
                                        ref,
                                        item,
                                        TrackAction.play,
                                        playbackContext: playbackContext,
                                        bulkId: list.activeBulkId,
                                      ),
                                      onAction: (TrackAction action) =>
                                          handleTrackAction(
                                            context,
                                            ref,
                                            item,
                                            action,
                                            playbackContext: playbackContext,
                                            bulkId: list.activeBulkId,
                                          ),
                                      onLongPress: () => showTrackActionSheet(
                                        context,
                                        ref,
                                        item,
                                        playbackContext: playbackContext,
                                        bulkId: list.activeBulkId,
                                      ),
                                    ),
                                  ),
                          );
                        },
                      ),
                ],
              ),
            ),
          for (final Widget section in extraSections) ...<Widget>[
            const SizedBox(height: 20),
            section,
          ],
        ],
      ),
    );
  }
}

/// Cabecera de detalle (M:L325-344).
class _Hero extends StatelessWidget {
  const _Hero({
    required this.topInset,
    required this.tint,
    required this.cover,
    required this.kicker,
    required this.title,
    required this.meta,
    required this.metaExtra,
    required this.buttons,
  });

  final Widget? metaExtra;
  final double topInset;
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
          colors: <Color>[tint.withValues(alpha: 0.45), AppColors.app],
        ),
      ),
      child: Padding(
        padding: EdgeInsets.fromLTRB(
          pageSideGap,
          topInset + 22,
          pageSideGap,
          22,
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            const RoundBackButton(overHero: true),
            const SizedBox(height: 16),
            Row(
              crossAxisAlignment: CrossAxisAlignment.end,
              children: <Widget>[
                DecoratedBox(
                  decoration: BoxDecoration(
                    boxShadow: <BoxShadow>[
                      BoxShadow(
                        color: AppColors.elevationShadow,
                        blurRadius: 46,
                        offset: const Offset(0, 26),
                        spreadRadius: -22,
                      ),
                    ],
                  ),
                  child: cover,
                ),
                const SizedBox(width: 16),
                Expanded(
                  child: Padding(
                    padding: const EdgeInsets.only(bottom: 4),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: <Widget>[
                        Text(
                          kicker.toUpperCase(),
                          style: AppTypography.heroKicker,
                        ),
                        const SizedBox(height: 7),
                        Text(title, style: AppTypography.heroTitle),
                        const SizedBox(height: 7),
                        Text(
                          meta,
                          style: AppTypography.caption.copyWith(height: 1.45),
                        ),
                        if (metaExtra != null) ...<Widget>[
                          const SizedBox(height: 4),
                          metaExtra!,
                        ],
                      ],
                    ),
                  ),
                ),
              ],
            ),
            if (buttons.isNotEmpty) ...<Widget>[
              const SizedBox(height: 16),
              Row(children: buttons),
            ],
          ],
        ),
      ),
    );
  }
}

/// Botón atrás redondo de 40 px (M:L327, L432).
class RoundBackButton extends StatelessWidget {
  const RoundBackButton({
    this.background,
    this.onPressed,
    this.overHero = false,
    super.key,
  });

  /// `null` vale el relleno fantasma de la paleta activa (ADR-0045).
  final Color? background;

  /// Sobre el degradado de una cabecera de detalle se usa el fondo de la app
  /// al 50 % (`rgba(var(--bgrgb), .5)` del diseño, Melora App.dc.html L336):
  /// se mueve con el tema igual que el chevron.
  final bool overHero;

  /// Por defecto vuelve atrás en la pila; si no hay nada detrás, a Home.
  final VoidCallback? onPressed;

  @override
  Widget build(BuildContext context) {
    return Semantics(
      button: true,
      label: MaterialLocalizations.of(context).backButtonTooltip,
      child: GestureDetector(
        onTap:
            onPressed ??
            () {
              if (context.canPop()) {
                context.pop();
              } else {
                context.go(Routes.home);
              }
            },
        child: Container(
          width: 40,
          height: 40,
          alignment: Alignment.center,
          decoration: BoxDecoration(
            color:
                background ??
                (overHero
                    ? AppColors.app.withAlpha(0x80)
                    : AppColors.ghostFill),
            shape: BoxShape.circle,
          ),
          child: Icon(
            Icons.chevron_left_rounded,
            color: AppColors.textPrimary,
            size: 24,
          ),
        ),
      ),
    );
  }
}

/// Tarjeta de estado de una lista (M:L346-357): un chip por cada estado con
/// pistas, y la nota sobre el orden de descarga cuando hay algo en marcha.
///
/// `D-82` §5: la cabecera enseña solo el **resumen agregado**; cada fila lleva
/// su propio estado.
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

    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: pageSideGap),
      child: Container(
        padding: const EdgeInsets.all(15),
        decoration: BoxDecoration(
          color: AppColors.surface,
          borderRadius: BorderRadius.circular(18),
          border: Border.all(color: AppColors.cardBorder),
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            Wrap(
              spacing: 8,
              runSpacing: 8,
              children: <Widget>[
                for (final (Availability, int) chip in chips)
                  StateCountChip(availability: chip.$1, count: chip.$2),
              ],
            ),
            if (inProgress) ...<Widget>[
              const SizedBox(height: 12),
              Text(
                AppStrings.detailPriorityNote,
                style: AppTypography.caption,
              ),
            ],
          ],
        ),
      ),
    );
  }
}

/// Chip "4 On your server" con el punto y el color del estado (M:L350-352).
class StateCountChip extends StatelessWidget {
  const StateCountChip({
    required this.availability,
    required this.count,
    super.key,
  });

  final Availability availability;
  final int count;

  @override
  Widget build(BuildContext context) {
    final Color color = AppColors.colorForAvailability(availability);
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 7),
      decoration: BoxDecoration(
        color: AppColors.tint(color, 0.14),
        borderRadius: BorderRadius.circular(99),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: <Widget>[
          Container(
            width: 6,
            height: 6,
            decoration: BoxDecoration(color: color, shape: BoxShape.circle),
          ),
          const SizedBox(width: 7),
          Text(
            '$count ${AppStrings.availabilityLabel(availability, MeloraShell.mobile)}',
            style: AppTypography.chip.copyWith(
              fontSize: 12,
              fontWeight: FontWeight.w700,
              color: color,
            ),
          ),
        ],
      ),
    );
  }
}

/// Botón Play del hero: ancho, 50 px, degradado cian (M:L340).
class PlayButton extends ConsumerWidget {
  const PlayButton({
    required this.list,
    this.playbackContext = PlaybackContext.other,
    this.fromRouteTarget,
    super.key,
  });

  final TrackList list;
  final PlaybackContext playbackContext;
  final String? fromRouteTarget;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    return PrimaryButton(
      label: AppStrings.albumPlay,
      size: ButtonSize.medium,
      cyan: true,
      shell: MeloraShell.mobile,
      onPressed: list.items.isEmpty
          ? null
          : () => playList(
              ref,
              list,
              playbackContext: playbackContext,
              fromRouteTarget: fromRouteTarget,
            ),
    );
  }
}

/// Reproduce las pistas **disponibles** de una lista, en orden o barajadas
/// según el interruptor de aleatorio (el del hero y el del reproductor son el
/// mismo). `QueueController.setQueue` baraja la cola nueva si está activo.
///
/// Las que no están en el servidor se saltan: reproducir no descarga nada
/// (`D-09`). Si no hay ninguna disponible, se dice.
void playList(
  WidgetRef ref,
  TrackList list, {
  PlaybackContext playbackContext = PlaybackContext.other,
  String? fromRouteTarget,
}) {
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
  final String routeTarget =
      fromRouteTarget ??
      _routeTargetFor(ref.read(catalogControllerProvider.notifier), list);
  ref
      .read(queueControllerProvider.notifier)
      .setQueue(
        playableIds,
        fromLabel: list.title,
        fromRouteTarget: routeTarget,
        // Alimenta `QueueController.trackForTrackId` para que `next()`/
        // `previous()` puedan arrancar audio real al avanzar dentro de esta
        // cola -- sin esto no hay forma de resolver el `assetId` de una
        // pista del servidor a partir de solo su id (ver el docstring de
        // `QueueController._tracksById`).
        tracksByTrackId: <String, Track>{
          for (final TrackListItem item in list.items)
            if (item.availability == Availability.available)
              item.track.id: item.track,
        },
      );
  final PlaybackController playback = ref.read(
    playbackControllerProvider.notifier,
  );
  final String nowPlayingTrackId = ref
      .read(queueControllerProvider.notifier)
      .nowPlayingTrackId!;
  // La cola pudo barajarse: se busca por id en vez de asumir
  // `playableIds.first`, para llevarse la `Track` de verdad de quien quedó
  // primera.
  Track? nowPlayingTrack;
  for (final TrackListItem item in list.items) {
    if (item.track.id == nowPlayingTrackId) {
      nowPlayingTrack = item.track;
      break;
    }
  }
  playback.playTrack(
    nowPlayingTrackId,
    track: nowPlayingTrack,
    fromLabel: list.title,
    fromRouteTarget: routeTarget,
    context: playbackContext,
  );
  // El Play grande cambiaba de pista sin pedir nunca audio real: el panel
  // se actualizaba y el botón pasaba a pausa, pero el reloj se quedaba en
  // 0:00 (defecto reportado por el owner, 2026-10-13). Mismo disparador que
  // `next()`/`previous()` -- no-op si `nowPlayingTrack` es una pista mock de
  // M0 sin `assetId`.
  playback.startRealAudioIfAvailable(nowPlayingTrack);
}

/// Si le gusta la pista de [item] ahora: lo que el usuario hizo en esta
/// sesión manda sobre el `user_state` con el que se cargó la fila (M10 §2.5).
bool isRowLiked(WidgetRef ref, TrackListItem item) => ref
    .read(librarySavesControllerProvider)
    .isTrackLiked(item.track.id, rowSaysLiked: item.userState.isLiked);

/// Ejecuta una acción de pista.
///
/// `D-09`: tocar una pista que no está disponible **no la reproduce**. Pide
/// confirmación para descargarla; si ya se está descargando para este usuario,
/// avisa y **no crea otra solicitud**.
void handleTrackAction(
  BuildContext context,
  WidgetRef ref,
  TrackListItem item,
  TrackAction action, {
  PlaybackContext playbackContext = PlaybackContext.other,
  String? bulkId,
}) {
  final ToastController toast = ref.read(toastControllerProvider.notifier);
  final String trackId = item.track.id;

  switch (action) {
    case TrackAction.play:
      final PlayRequestOutcome outcome = ref
          .read(playbackControllerProvider.notifier)
          .requestPlay(
            trackId,
            item.availability,
            track: item.track,
            context: playbackContext,
          );
      switch (outcome) {
        case PlayRequestOutcome.playing:
          _playRealAudioIfAvailable(ref, item);
        case PlayRequestOutcome.confirmDownload:
          _confirmDownload(context, ref, item);
        case PlayRequestOutcome.showDownloadProgress:
          // Tocar una fila en cola con lote la pasa la primera de su lote
          // (M15 C2, D-227). En cola sin rotar («Paused by you», suelta, sin
          // lote activo) (spec §3 C2); los demás estados en curso siguen avisando.
          if (!_rotateFromList(context, ref, item, bulkId) &&
              item.availability != Availability.queued) {
            toast.show(AppStrings.downloadAlreadyInProgress);
          }
      }
    case TrackAction.playNext:
      ref
          .read(queueControllerProvider.notifier)
          .playNext(trackId, track: item.track);
      toast.show(AppStrings.toastPlayingNext);
    case TrackAction.addToQueue:
      ref
          .read(queueControllerProvider.notifier)
          .addToQueue(trackId, track: item.track);
      toast.show(AppStrings.toastAddedToQueue);
    case TrackAction.addToPlaylist:
      showAddToPlaylistSheet(context, ref, trackId);
    case TrackAction.like:
    case TrackAction.unlike:
      final bool wasLiked = isRowLiked(ref, item);
      final LibrarySavesController saves = ref.read(
        librarySavesControllerProvider.notifier,
      );
      unawaited(wasLiked ? saves.unlike(trackId) : saves.like(trackId));
      // Cada shell tiene sus textos (barra y panel de escritorio usan los suyos).
      final bool isDesktop =
          ref.read(meloraShellProvider) == MeloraShell.desktop;
      toast.show(
        wasLiked
            ? (isDesktop ? AppStrings.favRemovedDesktop : AppStrings.favRemoved)
            : (isDesktop ? AppStrings.favAddedDesktop : AppStrings.favAdded),
      );
    case TrackAction.goToAlbum:
      if (item.track.albumId case final String albumId) {
        openScreen(
          context,
          ref,
          ref.read(catalogControllerProvider.notifier).albumRoute(albumId),
        );
      }
    case TrackAction.goToArtist:
      openScreen(
        context,
        ref,
        ref
            .read(catalogControllerProvider.notifier)
            .artistRoute(item.track.artistId),
      );
    case TrackAction.goToRadio:
      unawaited(startRadioFromTrack(context, ref, item));
    case TrackAction.download:
      // El botón "Download" explícito ya es la confirmación del usuario
      // (a diferencia de tocar play sobre una pista ausente, `D-09`): va
      // directo a identificar y pedir, sin pasar por `_confirmDownload`.
      _identifyThenDownload(context, ref, item);
    case TrackAction.cancelDownload:
      // El toast decía "cancelado" aunque nadie llamara al servidor (el
      // defecto medido por el owner): `downloads.cancelRequest` era el
      // controlador simulado de M0 y operaba sobre su propia lista en
      // memoria, muda si la pista no estaba ahí. Cablear el repositorio
      // real es el mismo patrón que `requestRealDownload`, más abajo.
      _cancelRealDownload(context, ref, trackId: trackId);
    case TrackAction.retryDownload:
      // Mismo `POST /me/downloads` que el "Try again" de la pantalla de
      // Descargas (`on_failed: retry`); el toast lo decide la respuesta real.
      unawaited(
        requestRealDownload(
          context,
          ref,
          trackId: trackId,
          variantKey: item.track.variantKey,
          title: item.track.title,
          retryFailed: true,
        ),
      );
    case TrackAction.choosePick:
      showNeedsPickSheet(
        context,
        ref,
        trackId,
        variantKey: item.track.variantKey,
      );
    case TrackAction.reprioritise:
      _rotateFromList(context, ref, item, bulkId);
  }
}

/// Rota [item] desde una lista y dice si lo hizo. Manda la fila del almacén de
/// Downloads (W1): rota desde cualquier ruta aunque la lista no tenga el lote
/// activo. Solo sin fila en el almacén cae al lote activo de la lista.
bool _rotateFromList(
  BuildContext context,
  WidgetRef ref,
  TrackListItem item,
  String? bulkId,
) {
  final DownloadListRow? storeRow = rotatableStoreRowOf(ref, item);
  if (storeRow != null) {
    unawaited(
      rotateListItemByStoreRow(context, row: storeRow, trackId: item.track.id),
    );
    return true;
  }
  if (_isRotatable(item, bulkId)) {
    unawaited(rotateListItem(context, bulkId: bulkId!, trackId: item.track.id));
    return true;
  }
  return false;
}

/// Rotable: en cola, con lote activo en esta lista y con `reprioritise`
/// anunciada por el servidor (nunca en «Paused by you» ni en una suelta).
bool _isRotatable(TrackListItem item, String? bulkId) =>
    bulkId != null &&
    item.availability == Availability.queued &&
    item.availableActions.contains(TrackAction.reprioritise);

/// Si la pista que acaba de pasar a "now playing" tiene un asset de verdad
/// (`track.assetId`, ADR-0011 §7.1), pide su ticket y la reproduce con el
/// decoder real (ADR-0018, M17 P7).
///
/// Delega en `PlaybackController.startRealAudioIfAvailable` (y de ahí en
/// `_startRealAudioAndReconcile`) en vez de llamar a `playRealAudioForAsset`
/// directamente: era el único disparador de «tocar una fila de pista»
/// --álbum, playlist, Home, búsqueda, descargas, la fila de escritorio y su
/// menú contextual, todos pasan por aquí vía `handleTrackAction`-- que se
/// saltaba la reconciliación de la ventana de carga (hallazgo H1 de la
/// revisión de M18): pausar dentro de esa ventana dejaba sonando la pista
/// entera con el botón ya en «pausa».
///
/// Las pistas del catálogo simulado de M0 nunca llevan `assetId`; esa guarda
/// y la de `baseUrl` ya viven dentro de `startRealAudioIfAvailable`, así que
/// no se repiten aquí.
void _playRealAudioIfAvailable(WidgetRef ref, TrackListItem item) {
  ref
      .read(playbackControllerProvider.notifier)
      .startRealAudioIfAvailable(item.track);
}

/// Identificar primero, y preguntar si Melora duda (M12).
///
/// El plan de M12 §2.1 dice que el disparador de la identificación es **pulsar
/// descargar**, y el prototipo lo dibuja así. Hasta que el owner lo probó en la
/// build de Windows, esto llamaba directamente al controlador de mocks de M0 y
/// la identificación no ocurría nunca desde la interfaz: la hoja estaba cableada
/// y el disparador no.
///
/// Ninguna prueba lo veía, y es el mismo hueco entre capas que S5: las del
/// cliente ejercitan el controlador directamente, las del servidor ejercitan las
/// rutas, y el cable quedaba justo en medio.
///
/// **Si el servidor no conoce la pista** -- las playlists del lateral siguen
/// siendo mocks de M0 -- se dice y no se sigue. Antes esa pista entraba en la
/// máquina de estados de la demo y parecía descargarse; eso era mentira.
///
/// Identificar **no** pide la descarga: solo confirma qué audio es. Hasta que
/// el owner lo encontró, esta función se paraba ahí y enseñaba "Requested"
/// igualmente -- el toast afirmaba una solicitud que nadie había mandado
/// (hallazgo que cierra esta pieza, M13). Cuando la identificación se
/// resuelve sola (`resolved_auto`), ahora sigue a [_requestRealDownload],
/// que es quien de verdad llama a `POST /me/downloads`.
Future<void> _identifyThenDownload(
  BuildContext context,
  WidgetRef ref,
  TrackListItem item,
) async {
  final NeedsPickController controller = ref.read(
    needsPickControllerProvider.notifier,
  );
  await controller.start(item.track.id);
  if (!context.mounted) {
    return;
  }

  final NeedsPickState estado = ref.read(needsPickControllerProvider);
  if (estado.status == NeedsPickStatus.needsChoice) {
    showNeedsPickSheet(
      context,
      ref,
      item.track.id,
      variantKey: item.track.variantKey,
    );
    return;
  }

  if (estado.status == NeedsPickStatus.settled &&
      estado.serverState == 'resolved_auto') {
    await requestRealDownload(
      context,
      ref,
      trackId: item.track.id,
      variantKey: item.track.variantKey,
      title: item.track.title,
    );
    return;
  }

  // `no_candidates`, `transient_failure`, `insufficient_metadata` o un
  // fallo de la propia identificación: ninguno confirma una identidad, así
  // que ninguno pide una descarga. `needsPickMessageFor` ya sabe decir cuál
  // de los tres es.
  ref.read(toastControllerProvider.notifier).show(needsPickMessageFor(estado));
}

/// Pide de verdad la descarga de una pista ya identificada.
///
/// `POST /me/downloads` puede terminar en cuatro sitios distintos (`downloads_
/// repository.dart`) y no significan lo mismo: "ya la tenías" no es "pedida",
/// y a una que falló antes no se la reintenta sola. Cada uno tiene su propio
/// texto por eso.
///
/// Pública y con parámetros escalares -- no un `TrackListItem` -- porque
/// `needs_pick_screen.dart` la reutiliza tras una elección manual (M13): ese
/// camino nunca tiene la fila completa, solo lo que el expediente de matching
/// guarda. Dos sitios decidiendo qué toast corresponde a cada respuesta del
/// servidor habrían divergido tarde o temprano.
Future<void> requestRealDownload(
  BuildContext context,
  WidgetRef ref, {
  required String trackId,
  required String variantKey,
  required String title,
  bool retryFailed = false,
}) async {
  final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
  final ToastController toast = ref.read(toastControllerProvider.notifier);
  if (baseUrl == null) {
    toast.show(AppStrings.downloadRequestFailed);
    return;
  }

  // La respuesta es del usuario que pulsó: si la sesión cambia mientras el
  // servidor contesta, ni se pinta en las filas del nuevo usuario ni se avisa.
  final String? requesterId = ref.read(sessionControllerProvider).user?.id;
  final ProviderContainer container = ProviderScope.containerOf(
    context,
    listen: false,
  );
  final int playlistsGeneration = ref
      .read(playlistsControllerProvider.notifier)
      .sessionGeneration;
  final int likedGeneration = ref
      .read(likedSongsControllerProvider.notifier)
      .sessionGeneration;
  final RequestDownloadResult result = retryFailed
      ? await ref
            .read(downloadRetryRepositoryProvider)
            .retryFailedDownload(
              baseUrl: baseUrl,
              trackId: trackId,
              variantKey: variantKey,
              origin: explicitDownloadOrigin,
            )
      : await ref
            .read(downloadsRepositoryProvider)
            .requestDownload(
              baseUrl: baseUrl,
              trackId: trackId,
              variantKey: variantKey,
              origin: explicitDownloadOrigin,
            );
  if (container.read(sessionControllerProvider).user?.id != requesterId) {
    return;
  }
  // Antes que nada: sube el suelo de filas del almacén, para que una lectura
  // que salió antes de esta acción no la deshaga (M19 C4i1). Salir de la
  // pantalla no lo impide: el servidor ya aplicó la acción (M19 C4j).
  if (result case RequestDownloadSuccess(:final response)) {
    container
        .read(downloadSyncStoreProvider.notifier)
        .applyActionResponse(
          version: response.version,
          answeredKey: downloadRowKey(
            trackId: trackId,
            variantKey: variantKey,
            externalVideoId: null,
          ),
          rows: true,
        );
  }
  if (!context.mounted) {
    return;
  }

  switch (result) {
    case RequestDownloadSuccess(:final response):
      // La misma pista puede estar en playlists abiertas o cargadas: su
      // controlador es independiente del de las demás listas (D-175).
      ref
          .read(playlistsControllerProvider.notifier)
          .applyDownloadResult(
            trackId,
            response,
            sessionGeneration: playlistsGeneration,
          );
      // Y en Liked Songs: la lista es de otro controlador (M10 C7).
      ref
          .read(likedSongsControllerProvider.notifier)
          .applyDownloadResult(
            trackId,
            response,
            sessionGeneration: likedGeneration,
          );
      // La página externa de álbum sondea sus filas del catálogo con esto.
      ref
          .read(catalogDownloadRequestedProvider.notifier)
          .report(trackId, response: response);
      toast.show(_downloadResultMessageFor(response, title));
    case RequestDownloadFailure(:final code):
      toast.show(_downloadErrorMessageFor(code));
  }
}

String _downloadResultMessageFor(
  RequestDownloadResponse response,
  String title,
) => switch (response.result) {
  DownloadResult.created => AppStrings.downloadRequestedFor(title),
  DownloadResult.joined => AppStrings.downloadAlreadyInProgress,
  DownloadResult.accepted => AppStrings.downloadStartedFor(title),
  DownloadResult.alreadyInPool => AppStrings.downloadAlreadyOnServer(title),
  DownloadResult.previousFailureSkipped =>
    AppStrings.downloadPreviousFailureSkipped(title),
};

String _downloadErrorMessageFor(DownloadsErrorCode code) => switch (code) {
  DownloadsErrorCode.forbidden => AppStrings.downloadNotAllowed,
  DownloadsErrorCode.notFound => AppStrings.downloadTrackNotFound,
  DownloadsErrorCode.serverRouteMissing => AppStrings.downloadServerOutdated,
  DownloadsErrorCode.identityUnconfirmed =>
    AppStrings.downloadIdentityNotConfirmed,
  DownloadsErrorCode.argumentsInconsistent => AppStrings.downloadRequestInvalid,
  DownloadsErrorCode.quotaExceeded => AppStrings.downloadQuotaExceeded,
  DownloadsErrorCode.network ||
  DownloadsErrorCode.invalidResponse => AppStrings.downloadRequestFailed,
};

/// Cancela de verdad la descarga pendiente de [trackId] (M13, cierre del
/// defecto medido por el owner: pulsación larga -> hoja -> "Cancel
/// download" mostraba el toast de éxito sin que ninguna petición saliera).
///
/// **De dónde sale el `job_id`.** La fila solo conoce el `track_id`, y
/// `POST .../cancel` pide el `job_id`. No se guarda el que devolvió
/// `requestDownload` (`RequestDownloadResponse.download.jobId`) porque ese
/// valor solo cubriría una descarga pedida *desde esta misma sesión*: una
/// pedida antes, en otro dispositivo o en una sesión anterior -- que es
/// justo la que lleva un rato en marcha y la que el usuario más querrá
/// cancelar -- no habría quedado en memoria aquí. En vez de inventar un
/// estado nuevo para guardarlo, se resuelve con lo que ya existe:
/// `GET /me/downloads` (`listDownloads`), que devuelve **solo las
/// solicitudes propias** del usuario autenticado con su `job_id` y su
/// `track_id` (ADR-0011 §9, fila de la tabla de `/me/downloads`). Buscar
/// ahí el `trackId` de esta fila, justo antes de cancelar, es además la
/// única confirmación de la que este cliente puede fiarse de que el job es
/// del usuario: `POST .../cancel` responde siempre `200` sin distinguirlo
/// (`D-83`), así que el `200` solo. No basta para decir "cancelado" -- la
/// pertenencia hay que haberla comprobado antes, mirando la propia lista.
///
/// Si la pista no aparece en esa lista, no hay nada propio que cancelar
/// (ya se descargó, falló, se canceló antes, o nunca llegó a pedirse desde
/// este usuario) y no se llama a `cancel` en absoluto: llamarlo igual
/// "funcionaría" (el `200` enmascarado lo disimularía) pero el toast
/// afirmaría una cancelación que no existió.
Future<void> _cancelRealDownload(
  BuildContext context,
  WidgetRef ref, {
  required String trackId,
}) async {
  final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
  final ToastController toast = ref.read(toastControllerProvider.notifier);
  if (baseUrl == null) {
    toast.show(AppStrings.downloadCancelFailed);
    return;
  }

  final String? requesterId = ref.read(sessionControllerProvider).user?.id;
  final ProviderContainer container = ProviderScope.containerOf(
    context,
    listen: false,
  );
  final DownloadsRepository repository = ref.read(downloadsRepositoryProvider);
  final DownloadListResult listResult = await repository.listDownloads(
    baseUrl: baseUrl,
  );
  if (!context.mounted) {
    return;
  }
  if (listResult is DownloadListFailure) {
    toast.show(AppStrings.downloadCancelFailed);
    return;
  }

  final List<DownloadInfoResponse> ownRequests =
      (listResult as DownloadListSuccess).response.items;
  final String? jobId = _ownJobIdFor(trackId, ownRequests);
  if (jobId == null) {
    toast.show(AppStrings.downloadCancelNothingToCancel);
    return;
  }

  final CancelDownloadResult cancelResult = await repository.cancelDownload(
    baseUrl: baseUrl,
    jobId: jobId,
  );
  if (container.read(sessionControllerProvider).user?.id != requesterId) {
    return;
  }
  if (cancelResult case CancelDownloadSuccess(:final response)) {
    container
        .read(downloadSyncStoreProvider.notifier)
        .applyActionResponse(version: response.version, rows: true);
  }
  if (!context.mounted) {
    return;
  }

  switch (cancelResult) {
    case CancelDownloadSuccess():
      // Encontrarla en `listDownloads` ya confirmó que el job es del
      // usuario (comentario de la función); el `200` de `cancel` es lo que
      // confirma que la petición se mandó y el servidor la procesó. Entre
      // los dos, y solo entre los dos, el toast puede decir "cancelado".
      ref
          .read(catalogDownloadRequestedProvider.notifier)
          .reportCancelled(trackId);
      toast.show(AppStrings.downloadCancelled);
    case CancelDownloadFailure(:final code):
      toast.show(_cancelErrorMessageFor(code));
  }
}

/// El `job_id` propio de [trackId], si `GET /me/downloads` lo lista. `null`
/// si esta pista no tiene ninguna solicitud propia ahora mismo.
String? _ownJobIdFor(String trackId, List<DownloadInfoResponse> ownRequests) {
  for (final DownloadInfoResponse request in ownRequests) {
    if (request.trackId == trackId) {
      return request.jobId;
    }
  }
  return null;
}

String _cancelErrorMessageFor(DownloadsErrorCode code) => switch (code) {
  DownloadsErrorCode.forbidden => AppStrings.downloadCancelNotAllowed,
  DownloadsErrorCode.serverRouteMissing =>
    AppStrings.downloadCancelServerOutdated,
  DownloadsErrorCode.notFound ||
  DownloadsErrorCode.identityUnconfirmed ||
  DownloadsErrorCode.argumentsInconsistent ||
  DownloadsErrorCode.quotaExceeded ||
  DownloadsErrorCode.network ||
  DownloadsErrorCode.invalidResponse => AppStrings.downloadCancelFailed,
};

/// Confirmación antes de descargar una pista que no está en el servidor
/// (`D-09`), con el estilo de hoja del prototipo. Sin ella, tocar una canción
/// no disponible lanzaría una descarga que el usuario no ha pedido.
///
/// [onConfirm] es lo que se pide al confirmar; por defecto el camino del
/// catálogo (`POST /me/downloads` por `track_id`). La fila del proveedor pasa el
/// suyo (`search-result` por `video_id`): no se mezclan.
void _confirmDownload(
  BuildContext context,
  WidgetRef ref,
  TrackListItem item, {
  VoidCallback? onConfirm,
  bool isRetry = false,
}) {
  showMeloraSheet<void>(
    context: context,
    title: isRetry
        ? AppStrings.retryConfirmTitle
        : AppStrings.downloadConfirmTitle,
    subtitle: isRetry
        ? AppStrings.retryConfirmMessage(item.track.title)
        : AppStrings.downloadConfirmMessage(item.track.title),
    // Es una confirmacion: en movil necesita su boton de cancelar, y en
    // escritorio lo pone la propia hoja.
    cancelOnMobile: true,
    children: <Widget>[
      PrimaryButton(
        label: isRetry
            ? AppStrings.retryConfirmAction
            : AppStrings.downloadConfirmAction,
        size: ButtonSize.medium,
        shell: MeloraShell.mobile,
        onPressed: () {
          closeMeloraSheet(context);
          if (onConfirm != null) {
            onConfirm();
          } else {
            _identifyThenDownload(context, ref, item);
          }
        },
      ),
    ],
  );
}

/// Toque sobre una fila del proveedor: ofrece la descarga por la ruta del
/// proveedor ([handleExternalAction]). Una fila fallida ofrece Try again en
/// lugar de Download y su toque confirma lo mismo. Null si la fila no ofrece
/// ninguna de las dos (sin permiso, o ya pedida): entonces es inerte.
VoidCallback? externalRowTapHandler(
  BuildContext context,
  WidgetRef ref,
  TrackListItem shown,
) {
  final TrackAction? action = shown.availableActions
      .where(
        (TrackAction a) =>
            a == TrackAction.download || a == TrackAction.retryDownload,
      )
      .firstOrNull;
  if (action == null) {
    // Una externa en «Matching…» dentro de un lote: el toque la sube (D-243).
    if (shown.availableActions.contains(TrackAction.reprioritise)) {
      return () => unawaited(
        handleExternalAction(context, ref, shown, TrackAction.reprioritise),
      );
    }
    return null;
  }
  return () => _confirmDownload(
    context,
    ref,
    shown,
    onConfirm: () =>
        unawaited(handleExternalAction(context, ref, shown, action)),
    isRetry: action == TrackAction.retryDownload,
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
  TrackAction.goToRadio => AppStrings.actionGoToRadio,
  TrackAction.download => AppStrings.actionDownload,
  TrackAction.cancelDownload => AppStrings.actionCancelDownload,
  TrackAction.retryDownload => AppStrings.actionRetryDownload,
  TrackAction.choosePick => AppStrings.actionChoosePick,
  TrackAction.reprioritise => AppStrings.actionReprioritise,
};
String _routeTargetFor(CatalogController catalog, TrackList list) =>
    switch (list.kind) {
      TrackListKind.album => catalog.albumRoute(list.id),
      TrackListKind.artist => catalog.artistRoute(list.id),
      TrackListKind.mix => Routes.mix(list.id),
      TrackListKind.playlist => Routes.playlist(list.id),
      TrackListKind.liked => Routes.libraryLiked,
      TrackListKind.history => Routes.libraryHistory,
      TrackListKind.searchResults => Routes.search,
      TrackListKind.downloads => Routes.downloads,
      TrackListKind.queue => Routes.queue,
    };

/// Las acciones de la hoja y del menu de escritorio. `reprioritise` solo actua
/// con un lote activo en la lista (`handleTrackAction`): sin el, un boton que
/// no hace nada no se ofrece.
List<TrackAction> menuActionsFor(
  WidgetRef ref,
  TrackListItem item,
  String? bulkId,
) {
  if (item.availableActions.isEmpty) {
    return const <TrackAction>[];
  }
  final bool canRotate =
      bulkId != null || rotatableStoreRowOf(ref, item) != null;
  final List<TrackAction> actions = item
      .actionsForLikeState(isLiked: isRowLiked(ref, item))
      .where(
        (TrackAction action) => canRotate || action != TrackAction.reprioritise,
      )
      .toList();
  if (canStartRadioFrom(item)) {
    // Junto a «Go to artist», como en Spotify; si la fila no lo trae (el
    // servidor no lo anuncia), tras «Go to album» o al final.
    final int anchor = actions.lastIndexWhere(
      (TrackAction action) =>
          action == TrackAction.goToArtist || action == TrackAction.goToAlbum,
    );
    actions.insert(
      anchor == -1 ? actions.length : anchor + 1,
      TrackAction.goToRadio,
    );
  }
  return actions;
}

/// Menú de acciones de una pista (`D-11`) con el estilo de hoja del
/// prototipo. Se abre con pulsación larga y con `⋯`; las acciones y su orden
/// salen de `trackActionsFor`, así que el menú nunca ofrece algo que el estado
/// o los permisos no permitan.
///
/// No-op si [item] no trae ninguna acción (revisión M18, prioridad 3): una
/// fila de la cola para una pista que solo trae el `assetId` del servidor
/// (`QueueScreen._fallbackTrackListItem`) fija `availableActions: const []`
/// a propósito -- no inventa "ir al álbum" ni ninguna otra acción para un id
/// que el catálogo simulado no conoce -- pero sigue enganchando la
/// pulsación larga igual que cualquier otra fila. Sin esta guarda, esa
/// pulsación abría una hoja con título y cero filas, en vez de no pasar
/// nada. El guard vive aquí, centralizado, porque `showTrackActionSheet`
/// tiene varios llamadores (cola, descargas, inicio, búsqueda, biblioteca,
/// `detail_scaffold`) y todos comparten el mismo riesgo si algún día dan una
/// `TrackListItem` sin acciones.
void showTrackActionSheet(
  BuildContext context,
  WidgetRef ref,
  TrackListItem item, {
  PlaybackContext playbackContext = PlaybackContext.other,
  String? bulkId,
}) {
  final List<TrackAction> actions = menuActionsFor(ref, item, bulkId);
  if (actions.isEmpty) {
    return;
  }
  showMeloraSheet<void>(
    context: context,
    title: item.track.title,
    subtitle: item.track.artistAndAlbumLabel,
    children: <Widget>[
      for (final TrackAction action in actions)
        SheetRow(
          title: trackActionLabel(action),
          destructive: action == TrackAction.cancelDownload,
          onTap: () {
            closeMeloraSheet(context);
            handleTrackAction(
              context,
              ref,
              item,
              action,
              playbackContext: playbackContext,
              bulkId: bulkId,
            );
          },
        ),
    ],
  );
}

/// Hoja "Add to playlist" (M:L1354-1362): las playlists del usuario, todas
/// privadas, y al final crear una nueva.
///
/// Las playlists salen del servidor (M9 C6): si aún no se han cargado se
/// esperan; si ya estaban, se enseñan y se refrescan de fondo (D-182).
void showAddToPlaylistSheet(
  BuildContext context,
  WidgetRef ref,
  String trackId,
) {
  unawaited(_openAddToPlaylistSheet(context, ref, trackId));
}

Future<void> _openAddToPlaylistSheet(
  BuildContext context,
  WidgetRef ref,
  String trackId,
) async {
  final PlaylistsController controller = ref.read(
    playlistsControllerProvider.notifier,
  );
  if (ref.read(playlistsControllerProvider).hasLoaded) {
    unawaited(controller.reload());
  } else {
    await controller.reload();
  }
  if (!context.mounted) {
    return;
  }
  final List<PlaylistSummary> playlists = ref
      .read(playlistsControllerProvider)
      .playlists;
  unawaited(
    showMeloraSheet<void>(
      context: context,
      title: AppStrings.addToPlaylistSheetTitle,
      subtitle: AppStrings.addToPlaylistSheetSubtitle,
      children: <Widget>[
        for (final PlaylistSummary playlist in playlists)
          SheetRow(
            title: playlist.name,
            subtitle: AppStrings.addToPlaylistRowSubtitle(playlist.trackCount),
            tag: '+',
            leading: PlaylistCover(
              tiles: <String>[
                for (final ServerArtwork tile in playlist.artworkTiles)
                  tile.artworkId,
              ],
              gradientKey: mock_catalog.coverGradientForList(playlist.id),
              fallbackLabel: playlist.name,
              size: 44,
              radius: BorderRadius.circular(12),
              initialsFontSize: 14,
              gloss: CoverGloss.none,
              decorative: true,
            ),
            onTap: () {
              closeMeloraSheet(context);
              unawaited(_addToPlaylist(context, ref, playlist, trackId));
            },
          ),
        SheetRow(
          title: AppStrings.addToPlaylistCreateNew,
          tag: '+',
          onTap: () {
            closeMeloraSheet(context);
            openScreen(context, ref, Routes.playlistNewWithTrack(trackId));
          },
        ),
      ],
    ),
  );
}

/// Añade [trackId] al final de [playlist]. El servidor decide si ya estaba
/// (D-175): ante `track_already_present` se pregunta y sólo «Add anyway»
/// repite con `allowDuplicate`.
Future<void> _addToPlaylist(
  BuildContext context,
  WidgetRef ref,
  PlaylistSummary playlist,
  String trackId,
) async {
  final PlaylistsController controller = ref.read(
    playlistsControllerProvider.notifier,
  );
  final ToastController toast = ref.read(toastControllerProvider.notifier);
  PlaylistsResult<PlaylistItemAdded> result = await controller.addItem(
    playlist.id,
    trackId,
  );
  if (result case PlaylistsFailure(
    code: PlaylistsErrorCode.trackAlreadyPresent,
  )) {
    if (!context.mounted || !await _confirmAddDuplicate(context, playlist)) {
      return;
    }
    result = await controller.addItem(
      playlist.id,
      trackId,
      allowDuplicate: true,
    );
  }
  final String? message = switch (result) {
    PlaylistsSuccess<PlaylistItemAdded>() => AppStrings.addedToPlaylist(
      playlist.name,
    ),
    PlaylistsFailure(code: PlaylistsErrorCode.limitReached) =>
      AppStrings.playlistLimitReached,
    // La sesión cambió: este resultado no es de quien mira ahora.
    PlaylistsFailure(code: PlaylistsErrorCode.sessionChanged) => null,
    PlaylistsFailure() => AppStrings.addToPlaylistFailed,
  };
  if (message != null) {
    toast.show(message);
  }
}

/// «Already added»: `true` sólo si el usuario elige «Add anyway».
Future<bool> _confirmAddDuplicate(
  BuildContext context,
  PlaylistSummary playlist,
) async {
  final bool? addAnyway = await showMeloraSheet<bool>(
    context: context,
    title: AppStrings.addToPlaylistDuplicateTitle,
    subtitle: AppStrings.addToPlaylistDuplicateBody(playlist.name),
    children: <Widget>[
      SheetRow(
        title: AppStrings.addToPlaylistAddAnyway,
        onTap: () => Navigator.of(context, rootNavigator: true).pop(true),
      ),
      SheetRow(
        title: AppStrings.addToPlaylistDontAdd,
        onTap: () => Navigator.of(context, rootNavigator: true).pop(false),
      ),
    ],
  );
  return addAnyway ?? false;
}

/// Si "Download all" tiene algo que hacer en [list]: alguna pista que no está
/// en el servidor o que ya viene de camino (a la que se adjuntaría). Las
/// disponibles no necesitan nada y las que esperan elección o reintento exigen
/// una acción propia (`D-82` §2), así que por sí solas no cuentan.
bool hasSomethingToDownload(TrackList list) => list.items.any(
  (TrackListItem item) => switch (item.availability) {
    Availability.notAvailable => !item.isRetired,
    Availability.queued ||
    Availability.downloading ||
    Availability.matching => true,
    Availability.available ||
    Availability.needsPick ||
    Availability.failed => false,
  },
);
