/// Playlist y mix, sobre la plantilla de detalle.
///
/// Tres variantes, y la diferencia importa:
/// - **Propia**: editable. Botón de editar en el hero. Sus filas,
///   cabecera y estado salen del detalle del servidor; dos ítems de la
///   misma pista se ven ambos y cada fila se identifica por `itemId`.
/// - **Importada de Spotify**: es una **copia**, no una sincronización.
///   Conserva su origen.
/// - **Mix** (`MixScreen`): de **solo lectura**, leído de
///   `GET /me/mixes/{id}`. Se puede guardar como playlist.
library;

import 'dart:async';
import 'dart:ui' show FlutterView;

import 'package:flutter/material.dart';
import 'package:flutter/semantics.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/layout_resolver.dart';
import '../../app/routing/routes.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../data/api/bulk_downloads_repository.dart'
    show BulkSource, BulkSourceKind;
import '../../data/api/catalog_responses.dart' show TrackListItemResponse;
import '../../data/api/mixes_repository.dart';
import '../../data/api/playlists_repository.dart';
import '../../domain/playback_context.dart';
import '../../domain/server_artwork.dart';
import '../../domain/track_list.dart';
import '../../mock/mock_catalog.dart' as mock_catalog;
import '../../data/api/realtime_channel.dart' show RealtimeOpen;
import '../../state/coalesced_reread.dart';
import '../../state/import_controller.dart';
import '../../state/import_sync.dart';
import '../../state/listen_accumulator.dart' show listenIdGeneratorProvider;
import '../../state/mixes_providers.dart';
import '../../state/realtime_channel_controller.dart';
import '../../state/recommendation_providers_provider.dart';
import '../../state/rotation_highlight.dart';
import '../../state/playlists_controller.dart';
import '../../state/playlist_view_sort.dart';
import '../../state/server_catalog_controller.dart';
import '../../state/session_controller.dart';
import '../../state/toast_controller.dart';
import '../../ui/empty_state.dart';
import '../../ui/mix_card.dart' show mixCoverGradientKey, mixDisplayTitle;
import '../../ui/strings/app_strings.dart';
import '../common/page_layout.dart' show pageSideGap;
import '../downloads/download_row_overlay.dart';
import '../downloads/needs_pick_screen.dart'
    show showNeedsPickSheetForResolution;
import '../downloads/list_header_refresh.dart';
import '../home/made_for_you_region.dart'
    show LastFmAttributionLink, openLastFmSite;
import '../playlists/reorder_playlist_item.dart';
import 'detail_meta.dart';
import 'detail_scaffold.dart';
import 'mix_attribution_footer.dart';
import 'playlist_import_progress.dart';
import 'unresolved_playlist_rows.dart';

class PlaylistScreen extends ConsumerStatefulWidget {
  const PlaylistScreen({required this.playlistId, super.key});

  final String playlistId;

  @override
  ConsumerState<PlaylistScreen> createState() => _PlaylistScreenState();
}

class _PlaylistScreenState extends ConsumerState<PlaylistScreen> {
  // Capturado en `initState`: `dispose` no puede leer `ref` con seguridad, y
  // la instancia del notifier no cambia mientras el provider siga vivo.
  late final PlaylistsController _playlistsController;
  late ListHeaderRefresh _headerRefresh;
  late final CoalescedReread _detailReread;
  bool _isBackupScheduled = false;

  @override
  void initState() {
    super.initState();
    _playlistsController = ref.read(playlistsControllerProvider.notifier);
    _detailReread = CoalescedReread(
      () => _playlistsController.openDetail(widget.playlistId),
    );
    _headerRefresh = _watchHeader();
    // Recarga cada vez que se abre. No se puede tocar el estado
    // durante el primer build.
    Future<void>.microtask(_open);
  }

  @override
  void didUpdateWidget(PlaylistScreen oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.playlistId != widget.playlistId) {
      _headerRefresh.dispose();
      _headerRefresh = _watchHeader();
      Future<void>.microtask(_open);
    }
  }

  /// Un lote de esta playlist o una fila suya que cambia relee la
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

  @override
  void dispose() {
    _headerRefresh.dispose();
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

  /// Respaldo sin canal en tiempo real: mientras la pantalla está
  /// abierta y la importación activa, relee el detalle cada pocos segundos. Con
  /// el canal abierto no hace nada: llegan los avisos.
  void _scheduleBackupReread() {
    if (_isBackupScheduled) {
      return;
    }
    _isBackupScheduled = true;
    ref.read(importSchedulerProvider)(importBackupInterval, () {
      _isBackupScheduled = false;
      if (!mounted) {
        return;
      }
      final PlaylistDetail? detail = ref
          .read(playlistsControllerProvider)
          .details[widget.playlistId]
          ?.detail;
      if (detail?.activeImport == null) {
        return;
      }
      if (ref.read(realtimeChannelControllerProvider) is! RealtimeOpen) {
        unawaited(_detailReread.request());
      }
      _scheduleBackupReread();
    });
  }

  /// Las filas sin pista de la lectura anterior que ahora tienen
  /// pista. Se anuncian (una, o un solo aviso agrupado) y la fila nueva se
  /// resalta en su sitio. Sin lectura previa (primera carga) no hay nada que
  /// comparar y no se anuncia.
  void _announceResolved(PlaylistDetail? previous, PlaylistDetail? next) {
    if (previous == null || next == null) {
      return;
    }
    final Map<String, PlaylistEntry> nowByItemId = <String, PlaylistEntry>{
      for (final PlaylistEntry entry in next.items) entry.itemId: entry,
    };
    final List<UnresolvedPlaylistItem> resolved = <UnresolvedPlaylistItem>[
      for (final UnresolvedPlaylistItem gap in previous.unresolvedItems)
        if (nowByItemId.containsKey(gap.itemId)) gap,
    ];
    if (resolved.isEmpty) {
      return;
    }
    final String message = resolved.length == 1
        ? AppStrings.importRowResolved(resolved.first.title)
        : AppStrings.importRowsResolved(resolved.length);
    final List<String> trackIds = <String>[
      for (final UnresolvedPlaylistItem gap in resolved)
        trackListItemFromResponse(nowByItemId[gap.itemId]!.row).track.id,
    ];
    final highlight = ref.read(rotationHighlightProvider.notifier);
    // Tras el fotograma: la fila con pista tiene que estar montada para que
    // el resaltado se anime desde cero.
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) {
        return;
      }
      trackIds.forEach(highlight.mark);
      unawaited(
        SemanticsService.sendAnnouncement(
          View.of(context),
          message,
          Directionality.of(context),
        ),
      );
    });
  }

  /// «Needs your pick»: la hoja de elección de la resolución. Al cerrarse se
  /// relee el detalle, porque elegir cambia la fila en el servidor.
  Future<void> _pick(UnresolvedPlaylistItem gap) async {
    await showNeedsPickSheetForResolution(
      context,
      ref,
      resolutionId: gap.resolutionId,
      trackId: null,
      variantKey: null,
      requestDownloadOnChoice: false,
    );
    if (mounted) {
      _open();
    }
  }

  Future<void> _remove(UnresolvedPlaylistItem gap) async {
    final ToastController toast = ref.read(toastControllerProvider.notifier);
    final PlaylistsErrorCode? failure = await _playlistsController.removeItem(
      widget.playlistId,
      gap.itemId,
    );
    if (failure != null) {
      toast.show(AppStrings.playlistActionFailed);
    }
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

    ref.listen<PlaylistDetail?>(
      playlistsControllerProvider.select(
        (PlaylistsState s) => s.details[widget.playlistId]?.detail,
      ),
      (PlaylistDetail? previous, PlaylistDetail? next) =>
          _announceResolved(previous, next),
    );

    // Un aviso de la importación que llena esta playlist relee el
    // detalle (agrupado). Sin importación activa el contador no se mira.
    final String? activeImportId = detail?.activeImport?.id;
    ref.listen<int>(
      importSyncProvider.select(
        (ImportSyncState s) => s.changes[activeImportId] ?? 0,
      ),
      (int? previous, int next) {
        if (activeImportId != null && next != previous) {
          unawaited(_detailReread.request());
        }
      },
    );
    if (activeImportId != null) {
      _scheduleBackupReread();
    }

    if (isDeleted || loaded?.error == PlaylistsErrorCode.notFound) {
      return _PlaylistMessage(
        icon: Icons.queue_music_outlined,
        message: AppStrings.playlistNotFound,
      );
    }
    if (detail == null) {
      if (loaded?.error != null) {
        return _PlaylistMessage(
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
    // Orden de vista: sólo cambia lo que se pinta y lo que suena desde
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

    final bool isSavedOrder = viewSort == PlaylistViewSort.saved;
    final List<UnresolvedRowSlot> unresolvedSlots = unresolvedSlotsFor(
      shown: shownEntries,
      unresolved: detail.unresolvedItems,
      isSavedOrder: isSavedOrder,
    );
    final String? originLink = spotifyPlaylistLink(playlist.origin);
    final String? rawMixTitle = playlist.savedFromMix?.title.trim();
    final String? mixTitle = rawMixTitle == null || rawMixTitle.isEmpty
        ? null
        : rawMixTitle;

    final String? description = playlist.description;
    final String counts = <String>[
      owner,
      ...songsAndMinutesLabel(
        trackCount: playlist.trackCount,
        totalSeconds: (detail.totalDurationMs / 1000).round(),
      ),
      if (playlist.unresolvedCount > 0)
        AppStrings.playlistPendingCount(playlist.unresolvedCount),
    ].where((String part) => part.isNotEmpty).join(' · ');

    return DetailScaffold(
      list: list,
      kicker: AppStrings.detailKindPlaylist,
      meta: description == null || description.isEmpty
          ? counts
          : '$counts\n$description',
      coverTiles: <String>[
        for (final ServerArtwork tile in playlist.artworkTiles) tile.artworkId,
      ],
      coverGradientKey: mock_catalog.coverGradientForList(playlist.id),
      playbackContext: PlaybackContext.playlist(playlist.id),
      // Una playlist no enseña la nota del orden de descarga.
      showPriorityNote: false,
      viewSortPlaylistId: playlist.id,
      // Arrastrar (escritorio) sólo en el orden guardado: con otra vista los
      // índices de la tabla no son los del servidor (como Spotify).
      // Con filas sin pista la tabla cuenta todas las filas, igual que el
      // servidor: los índices ya son los suyos.
      onReorderRows: !isSavedOrder
          ? null
          : unresolvedSlots.isEmpty
          ? (int oldIndex, int newIndex) => unawaited(
              reorderPlaylistItem(
                ref,
                playlistId: playlist.id,
                items: detail.items,
                oldIndex: oldIndex,
                newIndex: newIndex,
              ),
            )
          : (int oldIndex, int newIndex) => unawaited(
              reorderPlaylistRow(
                ref,
                playlistId: playlist.id,
                rowItemIds: <String>[
                  for (final MergedRow row in mergeRows(
                    shownEntries.length,
                    unresolvedSlots,
                  ))
                    row.unresolved?.itemId ??
                        shownEntries[row.trackIndex!].itemId,
                ],
                oldIndex: oldIndex,
                newIndex: newIndex,
              ),
            ),
      metaExtra:
          originLink == null && mixTitle == null && detail.activeImport == null
          ? null
          : Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                if (originLink != null)
                  ImportedFromSpotifyMark(link: originLink),
                if (mixTitle != null) _SavedFromMixNote(title: mixTitle),
                if (detail.activeImport case final ActivePlaylistImport active)
                  PlaylistImportProgress(activeImport: active),
              ],
            ),
      unresolvedSlots: unresolvedSlots,
      onPickUnresolved: (UnresolvedPlaylistItem gap) => unawaited(_pick(gap)),
      onRemoveUnresolved: (UnresolvedPlaylistItem gap) =>
          unawaited(_remove(gap)),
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

/// «Saved from» más el título del mix, bajo el título: nota discreta, sin enlace y
/// sin atribución de Last.fm; la playlist es normal y editable.
class _SavedFromMixNote extends StatelessWidget {
  const _SavedFromMixNote({required this.title});

  final String title;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 4),
      child: Text(
        AppStrings.playlistSavedFromMix(title),
        maxLines: 1,
        overflow: TextOverflow.ellipsis,
        style: AppTypography.caption.copyWith(color: AppColors.textSecondary),
      ),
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

/// Mix generado para el usuario: misma anatomía que una playlist,
/// pero de solo lectura y leído de `GET /me/mixes/{id}`. «Save as playlist»
/// copia la generación que se ve a una playlist del usuario.
class MixScreen extends ConsumerStatefulWidget {
  const MixScreen({required this.mixId, super.key});

  final String mixId;

  @override
  ConsumerState<MixScreen> createState() => _MixScreenState();
}

class _MixScreenState extends ConsumerState<MixScreen> {
  late ListHeaderRefresh _headerRefresh;

  @override
  void initState() {
    super.initState();
    _headerRefresh = _watchHeader();
  }

  @override
  void didUpdateWidget(MixScreen oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.mixId != widget.mixId) {
      _headerRefresh.dispose();
      _headerRefresh = _watchHeader();
    }
  }

  /// Cuando una fila del mix cambia en el almacén de descargas (la pista se
  /// encola y luego se publica), el detalle se vuelve a pedir: la fila que trajo
  /// `GET /me/mixes/{id}` al abrir dice «no está» y, al desaparecer la
  /// superposición de «Queued», volvería a mostrarlo. `invalidate` sobre el
  /// provider observado deja el valor anterior hasta que llega el nuevo, así
  /// que la página no parpadea ni muestra la rueda.
  ListHeaderRefresh _watchHeader() {
    final String mixId = widget.mixId;
    return ListHeaderRefresh(
      ref: ref,
      source: BulkSource(kind: BulkSourceKind.mix, id: mixId),
      items: () => <TrackListItem>[
        for (final TrackListItemResponse row
            in ref.read(mixDetailProvider(mixId)).value?.items ??
                <TrackListItemResponse>[])
          trackListItemFromResponse(row),
      ],
      onRefresh: () => ref.invalidate(mixDetailProvider(mixId)),
    );
  }

  @override
  void dispose() {
    _headerRefresh.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final String mixId = widget.mixId;
    final AsyncValue<MixDetail> loaded = ref.watch(mixDetailProvider(mixId));
    final MixDetail? detail = loaded.value;
    final Object? failure = loaded.error;
    // Un 404 al releer (p. ej. tras desvincular Last.fm) manda sobre el valor
    // previo que Riverpod conserva en el AsyncError: el mix ya no existe.
    final bool isGone =
        failure is MixesLoadException &&
        failure.code == MixesErrorCode.notFound;
    if (isGone) {
      return _PlaylistMessage(
        icon: Icons.auto_awesome_outlined,
        message: AppStrings.mixNotFound,
      );
    }
    if (detail == null) {
      if (failure != null) {
        return _PlaylistMessage(
          icon: Icons.cloud_off_outlined,
          message: AppStrings.mixLoadFailed,
        );
      }
      return const _PlaylistMessage(loading: true);
    }

    final MixSummary mix = detail.summary;
    final String name =
        ref.watch(sessionControllerProvider).user?.displayName ?? '';
    final List<TrackListItem> items = watchDownloadOverlay(ref, <TrackListItem>[
      for (final TrackListItemResponse row in detail.items)
        trackListItemFromResponse(row),
    ]);
    final String title = mixDisplayTitle(mix);
    // Una radio pedida se publica a las 5 pistas y sigue llenándose.
    final bool isBuilding =
        mix.kind == MixKind.radio &&
        mix.isFilling &&
        mix.itemCount < _radioMinPublish;
    final bool hasNoMusic =
        mix.kind == MixKind.radio && mix.itemCount == 0 && !mix.isFilling;
    final String emptyMessage = isBuilding
        ? AppStrings.radioBuilding
        : hasNoMusic
        ? AppStrings.radioNotEnoughMusic
        : AppStrings.mixEmpty;
    final TrackList list = TrackList(
      id: mix.id,
      kind: TrackListKind.mix,
      title: title,
      items: items,
      summary: TrackListDownloadSummary.from(items),
      bulkSource: BulkSource(kind: BulkSourceKind.mix, id: mix.id),
    );

    return DetailScaffold(
      list: list,
      kicker: AppStrings.mixBadge(mix.kind),
      meta: <String>[
        if (name.isNotEmpty) AppStrings.mixMadeFor(name),
        AppStrings.playlistTrackCountLabel(items.length),
        AppStrings.mixUpdated(mix.generatedAt),
      ].join(' · '),
      coverTiles: <String>[
        for (final ServerArtwork tile in mix.artwork) tile.artworkId,
      ],
      coverGradientKey: mixCoverGradientKey(mix.kind),
      showPriorityNote: false,
      rowKeys: <Key>[
        for (final TrackListItemResponse row in detail.items)
          ValueKey<String>(row.itemId),
      ],
      metaExtra: ref.watch(showsLastFmMixAttributionProvider)
          ? LastFmAttributionLink(
              onTap: () => unawaited(openLastFmSite(context, ref)),
            )
          : null,
      // Sin `generation` (servidor viejo) no hay qué copiar: sin botón.
      extraButtons: <Widget>[
        if (detail.generation case final int generation)
          _SaveMixAsPlaylistButton(mixId: mixId, generation: generation),
      ],
      extraSections: <Widget>[
        if (mix.kind == MixKind.genre &&
            ref.watch(showsListenBrainzAttributionProvider))
          MixAttributionFooter(
            horizontalPadding:
                ref.watch(meloraShellProvider) == MeloraShell.desktop
                ? 0
                : pageSideGap,
          ),
      ],
      leadingSections: <Widget>[
        if (isBuilding && items.isNotEmpty)
          DetailEmptyBody(
            message: AppStrings.radioBuilding,
            isBusy: true,
            shell: ref.watch(meloraShellProvider),
          ),
      ],
      emptyMessage: emptyMessage,
      emptyIsBusy: isBuilding,
    );
  }
}

/// Pistas con las que una radio bajo demanda se publica (`radio_on_demand_
/// min_publish`): por debajo, la pantalla sigue en «Building…».
const int _radioMinPublish = 5;

enum _SaveStatus { idle, saving, saved, failed }

/// «Save as playlist». Una pulsación intencionada = una clave
/// `Idempotency-Key`: cada pulsación crea otra copia, y el «Retry» de un fallo
/// reutiliza la clave de su pulsación para no crear una segunda si la primera
/// sí llegó.
class _SaveMixAsPlaylistButton extends ConsumerStatefulWidget {
  const _SaveMixAsPlaylistButton({
    required this.mixId,
    required this.generation,
  });

  final String mixId;
  final int generation;

  @override
  ConsumerState<_SaveMixAsPlaylistButton> createState() =>
      _SaveMixAsPlaylistButtonState();
}

class _SaveMixAsPlaylistButtonState
    extends ConsumerState<_SaveMixAsPlaylistButton> {
  _SaveStatus _status = _SaveStatus.idle;

  void _onPressed() {
    if (_status == _SaveStatus.saving) {
      return;
    }
    // Clave y generación van juntas: el servidor responde 409 si una misma
    // clave llega con otra generación, así que el Retry repite la petición
    // exacta aunque el mix se haya recargado entre medias.
    unawaited(
      _save(ref.read(listenIdGeneratorProvider)(), widget.generation),
    );
  }

  Future<void> _save(String idempotencyKey, int generation) async {
    // Todo lo que se necesita tras el `await` se toma antes: la pantalla puede
    // haberse cerrado y entonces `ref` y `context` ya no sirven.
    final ToastController toast = ref.read(toastControllerProvider.notifier);
    final GoRouter router = GoRouter.of(context);
    final PlaylistsController playlists = ref.read(
      playlistsControllerProvider.notifier,
    );
    final String mixId = widget.mixId;
    final FlutterView view = View.of(context);
    final TextDirection direction = Directionality.of(context);
    void announce(String message) =>
        unawaited(SemanticsService.sendAnnouncement(view, message, direction));
    void reloadMix() => ref.invalidate(mixDetailProvider(mixId));

    setState(() => _status = _SaveStatus.saving);
    announce(AppStrings.mixSaveSaving);
    final PlaylistsResult<PlaylistSummary> result = await playlists
        .saveMixAsPlaylist(
          mixId: mixId,
          mixGeneration: generation,
          localDate: _localDate(DateTime.now()),
          idempotencyKey: idempotencyKey,
        );
    switch (result) {
      case PlaylistsSuccess(:final value):
        if (mounted) {
          setState(() => _status = _SaveStatus.saved);
        }
        toast.showWithActions(
          AppStrings.playlistSavedAsPlaylistConfirmation,
          <ToastAction>[
            ToastAction(
              label: AppStrings.mixSaveOpen,
              onPressed: () =>
                  unawaited(router.push(Routes.playlist(value.id))),
            ),
          ],
        );
        announce(AppStrings.playlistSavedAsPlaylistConfirmation);
      case PlaylistsFailure(:final code):
        if (code == PlaylistsErrorCode.sessionChanged) {
          if (mounted) {
            setState(() => _status = _SaveStatus.idle);
          }
          return;
        }
        if (mounted) {
          setState(() => _status = _SaveStatus.failed);
        }
        final String message = switch (code) {
          PlaylistsErrorCode.mixGenerationGone =>
            AppStrings.mixSaveGenerationGone,
          PlaylistsErrorCode.limitReached => AppStrings.mixSaveLimitReached,
          PlaylistsErrorCode.idempotencyKeyReused =>
            AppStrings.mixSaveUnconfirmed,
          _ => AppStrings.mixSaveFailed,
        };
        // Reintentar sólo ayuda cuando el fallo es de red o de servidor: con
        // la generación caducada se recarga el mix, con el tope no cambia, con
        // la clave reutilizada el servidor repetiría el 409, y un mix que ya
        // no existe seguiría sin existir.
        final bool canRetry =
            code != PlaylistsErrorCode.mixGenerationGone &&
            code != PlaylistsErrorCode.limitReached &&
            code != PlaylistsErrorCode.idempotencyKeyReused &&
            code != PlaylistsErrorCode.notFound;
        if (code == PlaylistsErrorCode.mixGenerationGone && mounted) {
          reloadMix();
        }
        toast.showWithActions(message, <ToastAction>[
          if (canRetry && mounted)
            ToastAction(
              label: AppStrings.mixSaveRetry,
              onPressed: () {
                // Otra pulsación puede estar en vuelo: no se acepta una
                // segunda petición.
                if (mounted && _status != _SaveStatus.saving) {
                  unawaited(_save(idempotencyKey, generation));
                }
              },
            ),
        ]);
        announce(message);
    }
  }

  @override
  Widget build(BuildContext context) {
    return HeroSquareButton(
      icon: switch (_status) {
        _SaveStatus.saved => Icons.check_rounded,
        _SaveStatus.failed => Icons.error_outline_rounded,
        _ => Icons.playlist_add_rounded,
      },
      tooltip: AppStrings.playlistSaveAsPlaylist,
      active: _status == _SaveStatus.saved,
      busy: _status == _SaveStatus.saving,
      onPressed: _onPressed,
    );
  }
}

/// `YYYY-MM-DD` de la fecha del dispositivo: el servidor no conoce la zona del
/// usuario y nombra la playlist con ella.
String _localDate(DateTime now) {
  final String month = now.month.toString().padLeft(2, '0');
  final String day = now.day.toString().padLeft(2, '0');
  return '${now.year.toString().padLeft(4, '0')}-$month-$day';
}
