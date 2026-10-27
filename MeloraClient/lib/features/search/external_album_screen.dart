/// Álbum del proveedor externo (M7 C10, §3.2): se abre desde una fila de
/// álbum de la búsqueda que el servidor aún no tiene.
///
/// Se comporta como una playlist (D-209/D-214): Play y Shuffle reproducen sólo
/// las filas con audio, y Download all sale deshabilitado. Sin portada
/// (placeholder de D-143). Las pistas son de dos clases: la fila del catálogo
/// o la fila externa del proveedor, cuyo toque y Download van por
/// `requestExternalDownload`.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/layout_resolver.dart';
import '../../app/routing/routes.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/melora_shell.dart';
import '../../data/api/bulk_downloads_repository.dart'
    show BulkSource, BulkSourceKind;
import '../../data/api/catalog_responses.dart' show TrackListItemResponse;
import '../../data/api/external_page_repository.dart';
import '../../data/api/search_responses.dart';
import '../../domain/playback_context.dart';
import '../../domain/track_list.dart';
import '../../state/external_album_bulk.dart';
import '../../state/external_album_live_rows.dart';
import '../../state/external_page_providers.dart';
import '../../state/library_saves_controller.dart';
import '../../state/polling_lifecycle.dart';
import '../../state/server_catalog_controller.dart';
import '../../ui/empty_state.dart';
import '../../ui/error_state.dart';
import '../../ui/strings/app_strings.dart';
import '../catalog/catalog_detail_state.dart';
import '../detail/detail_meta.dart';
import '../downloads/download_row_overlay.dart' show watchDownloadOverlay;
import '../downloads/list_header_refresh.dart';
import '../detail/detail_scaffold.dart';
import 'external_track_item.dart';

class ExternalAlbumScreen extends ConsumerWidget {
  const ExternalAlbumScreen({required this.browseId, super.key});

  final String browseId;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final AsyncValue<ExternalPageResult<ExternalAlbumPage>> async = ref.watch(
      externalAlbumPageProvider(browseId),
    );
    void retry() => ref.invalidate(externalAlbumPageProvider(browseId));

    // Un `AsyncError` no debería ocurrir (el repositorio devuelve fallos como
    // valor); si ocurre, es un fallo reintentable como cualquier otro.
    return switch (async) {
      AsyncData(:final ExternalPageResult<ExternalAlbumPage> value) =>
        switch (value) {
          ExternalPageSuccess<ExternalAlbumPage>(:final page) => _fromPage(
            page,
            retry,
          ),
          ExternalPageFailure<ExternalAlbumPage>(:final error) => _fromError(
            error,
            retry,
          ),
        },
      AsyncError() => ExternalPageStateView(
        builder: (MeloraShell shell) => ErrorState(
          icon: Icons.cloud_off,
          title: AppStrings.catalogServerUnavailable,
          shell: shell,
          onRetry: retry,
        ),
      ),
      _ => const CatalogDetailLoadingView(),
    };
  }

  Widget _fromPage(ExternalAlbumPage page, VoidCallback retry) {
    final ExternalAlbumHeader? header = page.album;
    if (page.externalStatus != ExternalStatus.ok || header == null) {
      final bool isRateLimited =
          page.externalStatus == ExternalStatus.rateLimited;
      return ExternalPageStateView(
        builder: (MeloraShell shell) => ErrorState(
          icon: Icons.cloud_off,
          title: isRateLimited
              ? AppStrings.externalAlbumRateLimited
              : AppStrings.externalAlbumUnavailable,
          shell: shell,
          onRetry: retry,
        ),
      );
    }
    return _Loaded(header: header, page: page);
  }

  Widget _fromError(ExternalPageError error, VoidCallback retry) {
    return switch (error) {
      // Pedirlo otra vez no va a crear el álbum ni arreglar un id mal formado.
      ExternalPageError.notFound ||
      ExternalPageError.invalidBrowseId => ExternalPageStateView(
        builder: (MeloraShell shell) => EmptyState(
          icon: Icons.album_outlined,
          title: AppStrings.albumNotFound,
          shell: shell,
        ),
      ),
      ExternalPageError.unavailable ||
      ExternalPageError.network ||
      ExternalPageError.invalidResponse => ExternalPageStateView(
        builder: (MeloraShell shell) => ErrorState(
          icon: Icons.cloud_off,
          title: AppStrings.catalogServerUnavailable,
          shell: shell,
          onRetry: retry,
        ),
      ),
    };
  }
}

/// Pantalla completa centrada para un estado sin contenido; la comparte la
/// página de artista externa (C11).
class ExternalPageStateView extends ConsumerWidget {
  const ExternalPageStateView({required this.builder, super.key});

  final Widget Function(MeloraShell shell) builder;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    return Scaffold(
      backgroundColor: AppColors.app,
      body: Center(child: builder(ref.watch(meloraShellProvider))),
    );
  }
}

/// La fila del catálogo que la consulta halló para [row]; si no, la del
/// proveedor (el almacén le superpone después su estado de descarga).
TrackListItem albumProviderItem(
  ExternalTrackRow row,
  Map<String, TrackListItemResponse> found,
) {
  final TrackListItemResponse? materialized = found[row.videoId];
  return materialized == null
      ? externalTrackListItem(row)
      : trackListItemFromResponse(materialized);
}

/// La fila de la página sustituida por la de la consulta, si la hay.
///
/// La consulta nunca trae `upstream` y conserva `download` en las acciones, así
/// que una fila marcada como retirada del proveedor (D-258) conserva la marca y
/// pierde Download aunque tome el resto del estado vivo de la consulta.
TrackListItem albumOnServerItem(
  TrackListItemResponse row,
  Map<String, TrackListItemResponse> found,
) {
  final TrackListItemResponse? lookedUp = found[row.videoId];
  if (lookedUp == null || row.upstreamAvailable != false) {
    return trackListItemFromResponse(lookedUp ?? row);
  }
  final TrackListItem live = trackListItemFromResponse(lookedUp);
  return trackListItemFromResponse(row).copyWith(
    availability: live.availability,
    downloadProgress: live.downloadProgress,
    playbackState: live.playbackState,
    availableActions: <TrackAction>[
      for (final TrackAction action in live.availableActions)
        if (action != TrackAction.download &&
            action != TrackAction.retryDownload)
          action,
    ],
    userState: live.userState,
    acquisitionJob: live.acquisitionJob,
  );
}

class _Loaded extends ConsumerStatefulWidget {
  const _Loaded({required this.header, required this.page});

  final ExternalAlbumHeader header;
  final ExternalAlbumPage page;

  @override
  ConsumerState<_Loaded> createState() => _LoadedState();
}

class _LoadedState extends ConsumerState<_Loaded> with WidgetsBindingObserver {
  late final ExternalAlbumLiveRows _liveRows;
  late final ListHeaderRefresh _headerRefresh;

  ExternalAlbumBulk get _bulkNotifier =>
      ref.read(externalAlbumBulkProvider(header.browseId).notifier);

  ExternalAlbumHeader get header => widget.header;
  ExternalAlbumPage get page => widget.page;

  @override
  void initState() {
    super.initState();
    _liveRows = ref.read(
      externalAlbumLiveRowsProvider(header.browseId).notifier,
    );
    _bulkNotifier.track(page.activeBulk);
    _headerRefresh = ListHeaderRefresh(
      ref: ref,
      source: BulkSource(
        kind: BulkSourceKind.externalAlbum,
        id: header.browseId,
      ),
      items: () => <TrackListItem>[
        for (final ExternalPageTrack track in page.tracks)
          switch (track) {
            ExternalPageTrackOnServer(:final row) => trackListItemFromResponse(
              row,
            ),
            ExternalPageTrackFromProvider(:final row) => externalTrackListItem(
              row,
            ),
          },
      ],
      // Un cambio estructural (una pista termina de descargarse) y una foto del
      // canal piden lo mismo: lote y filas por `lookup`.
      onRefresh: () {
        _bulkNotifier.refresh();
        _liveRows.reread();
      },
    );
    _watchRows();
    WidgetsBinding.instance.addObserver(this);
  }

  @override
  void didUpdateWidget(_Loaded oldWidget) {
    super.didUpdateWidget(oldWidget);
    _watchRows();
  }

  void _watchRows() => _liveRows.watch(
    _providerVideoIds(),
    catalogRows: <String, String>{
      for (final ExternalPageTrack track in page.tracks)
        if (track is ExternalPageTrackOnServer && track.row.videoId != null)
          track.row.videoId!: track.row.track.id,
    },
  );

  // En segundo plano lo visible se queda viejo: se pausan las lecturas y se
  // reanudan sólo en `resumed` (como PlaylistScreen).
  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    applyPollingLifecycle(
      state,
      ref.read(meloraShellProvider),
      pause: () {
        _liveRows.pause();
        _bulkNotifier.pause();
      },
      resume: () {
        _liveRows.resume();
        _bulkNotifier.resume();
      },
    );
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _headerRefresh.dispose();
    super.dispose();
  }

  List<String> _providerVideoIds() => <String>[
    for (final ExternalPageTrack track in page.tracks)
      if (track is ExternalPageTrackFromProvider) track.row.videoId,
  ];

  @override
  Widget build(BuildContext context) {
    final List<ExternalPageTrack> tracks = page.tracks;
    // Filas que el sondeo ya encontró en el catálogo: sustituyen a la del
    // proveedor en su sitio.
    final Map<String, TrackListItemResponse> found = ref.watch(
      externalAlbumLiveRowsProvider(header.browseId),
    );
    final bool isSaved = ref.watch(
      librarySavesControllerProvider.select(
        (LibrarySavesState saves) =>
            saves.isSavedExternal(header.browseId, rowSaysSaved: page.isSaved),
      ),
    );
    final List<TrackListItem> items = watchDownloadOverlay(ref, <TrackListItem>[
      for (final ExternalPageTrack track in tracks)
        switch (track) {
          ExternalPageTrackOnServer(:final row) => albumOnServerItem(
            row,
            found,
          ),
          ExternalPageTrackFromProvider(:final row) => albumProviderItem(
            row,
            found,
          ),
        },
    ]);
    final Set<String> externalIds = <String>{
      for (final ExternalPageTrack track in tracks)
        if (track is ExternalPageTrackFromProvider &&
            !found.containsKey(track.row.videoId))
          track.row.videoId,
    };
    final TrackList list = TrackList(
      id: header.browseId,
      kind: TrackListKind.album,
      title: header.title,
      items: items,
      // Las filas del proveedor son `notAvailable`, así que el resumen de
      // siempre cuenta cuántas faltan en el servidor (M10 v2 A.4).
      summary: TrackListDownloadSummary.from(items),
      supportsBulkDownload: page.supportsBulkDownload,
      bulkSource: BulkSource(
        kind: BulkSourceKind.externalAlbum,
        id: header.browseId,
      ),
      // El lote adoptado o sondeado manda sobre el de la página, que es la
      // foto del momento de abrirla.
      activeBulk:
          ref.watch(externalAlbumBulkProvider(header.browseId)) ??
          page.activeBulk,
    );

    return DetailScaffold(
      list: list,
      kicker: AppStrings.albumKindAlbum,
      coverArtworkId: header.artwork?.artworkId,
      meta: albumHeroMeta(
        artistName: header.artists.join(', '),
        year: header.year,
        songsAndMinutesSegments: songsAndMinutesFromItems(items),
      ),
      playFromRouteTarget: Routes.albumPageFromBrowseId(header.browseId),
      playbackContext: PlaybackContext.externalAlbum(
        browseId: header.browseId,
        title: header.title,
      ),
      inertTrackIds: externalIds,
      extraButtons: <Widget>[
        if (page.canSaveAlbum)
          HeroSquareButton(
            icon: isSaved
                ? Icons.library_add_check_rounded
                : Icons.library_add_outlined,
            // Dice el estado, no la acción (como el álbum del catálogo).
            tooltip: isSaved
                ? AppStrings.albumSavedState
                : AppStrings.albumSaveShort,
            active: isSaved,
            // El controlador revierte y avisa si la escritura falla.
            onPressed: () {
              final LibrarySavesController saves = ref.read(
                librarySavesControllerProvider.notifier,
              );
              unawaited(
                isSaved
                    ? saves.unsaveExternalAlbum(header.browseId)
                    : saves.saveExternalAlbum(header.browseId),
              );
            },
          ),
      ],
      emptyMessage: AppStrings.albumEmpty,
    );
  }
}
