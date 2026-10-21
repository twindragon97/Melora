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
import '../../data/api/active_bulk.dart' show ActiveBulk;
import '../../data/api/bulk_downloads_repository.dart' show BulkSource, BulkSourceKind;
import '../../data/api/catalog_responses.dart' show TrackListItemResponse;
import '../../data/api/downloads_responses.dart'
    show DownloadListRow, DownloadRowState;
import '../../data/api/external_page_repository.dart';
import '../../data/api/search_responses.dart';
import '../../domain/playback_context.dart';
import '../../domain/track.dart' show Availability;
import '../../domain/track_list.dart';
import '../../state/external_album_bulk.dart';
import '../../state/external_album_live_rows.dart';
import '../../state/external_album_overlay.dart';
import '../../state/external_page_providers.dart';
import '../../state/library_saves_controller.dart';
import '../../state/polling_lifecycle.dart';
import '../../state/server_catalog_controller.dart';
import '../../state/server_downloads_controller.dart';
import '../../ui/empty_state.dart';
import '../../ui/error_state.dart';
import '../../ui/strings/app_strings.dart';
import '../catalog/catalog_detail_state.dart';
import '../detail/detail_meta.dart';
import '../downloads/download_row_overlay.dart' show watchDownloadOverlay;
import '../downloads/list_header_refresh.dart';
import '../downloads/download_row_support.dart' show availabilityOfRow, downloadProgressOfRow;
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

/// La fila del catálogo que el sondeo halló para [row]; si no, la del proveedor
/// con el estado que el servidor da a su descarga en `?view=rows` ([overlay]).
TrackListItem _providerItem(
  ExternalTrackRow row,
  Map<String, TrackListItemResponse> found,
  ExternalRowOverlay? overlay,
) {
  final TrackListItemResponse? materialized = found[row.videoId];
  if (materialized != null) {
    return trackListItemFromResponse(materialized);
  }
  final TrackListItem fromProvider = externalTrackListItem(row);
  if (overlay == null) {
    return fromProvider;
  }
  final DownloadListRow download = overlay.row;
  final Availability availability = availabilityOfRow(download);
  return fromProvider.copyWith(
    availability: availability,
    downloadProgress: download.rowState == DownloadRowState.downloading
        ? downloadProgressOfRow(download)
        : null,
    availableActions: availability == Availability.failed
        ? const <TrackAction>[TrackAction.download]
        : const <TrackAction>[],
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

  /// Cada programación sube éste: un tick con otro número ya no es el vigente.
  /// Todo cambio de éste debe ir acompañado de limpiar [_isOverlayTickPending]:
  /// un tick invalidado ya no llegará a hacerlo él mismo.
  int _overlayTick = 0;
  bool _isPaused = false;

  /// Hay un tick de la página esperando: la escucha no abre una segunda cadena.
  bool _isOverlayTickPending = false;

  /// La primera lectura de filas de este lote ya se pidió (L2).
  bool _hasRequestedFirstOverlayRead = false;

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
            ExternalPageTrackOnServer(:final row) =>
              trackListItemFromResponse(row),
            ExternalPageTrackFromProvider(:final row) =>
              externalTrackListItem(row),
          },
      ],
      onRefresh: () => _bulkNotifier.refresh(),
      onResync: () {
        _bulkNotifier.refresh();
        _liveRows.reread();
      },
    );
    _watchRows();
    WidgetsBinding.instance.addObserver(this);
    ref.listenManual<ActiveBulk?>(externalAlbumBulkProvider(header.browseId), (
      ActiveBulk? previous,
      ActiveBulk? next,
    ) {
      final bool wasActive =
          previous?.state.isActive ?? page.activeBulk?.state.isActive ?? false;
      if (wasActive && !(next?.state.isActive ?? false)) {
        _beginReconcile();
      }
    });
  }

  /// Tras acabar un lote (cancelado o completo) hay que volver a leer
  /// `?view=rows` una vez: con el lote ya parado la página deja de escuchar esa
  /// lista y la superposición se quedaría con las filas que tenía vigentes
  /// ("Matching") hasta cerrar la página.
  bool _isReconciling = false;
  int _reconcileFailures = 0;

  /// La página pasó a segundo plano antes de poder reconciliar: al volver se hace.
  bool _isReconcileOwed = false;

  /// La reconciliación se rindió sin una lectura buena posterior al fin: la
  /// próxima lectura buena de filas cuenta como esa lectura. Es seguro porque
  /// las lecturas fallidas de la reconciliación ya adelantaron la secuencia
  /// aplicada del sondeo de Descargas más allá de cualquier lectura vieja.
  bool _isPostEndReadOwed = false;

  void _beginReconcile() {
    _overlayNotifier.resetBatchEndReconcile();
    if (!_isReconciling) {
      _startReconcile();
    }
  }

  void _startReconcile() {
    _reconcileFailures = 0;
    _isReconciling = true;
    scheduleMicrotask(_reconcileOverlay);
  }

  /// Usa `refresh()` y no `refreshUnlessReading()`: una lectura que ya volaba
  /// cuando acabó el lote puede traer las filas viejas, y no vale como
  /// reconciliación. `refresh()` lanza otra y la vieja, si termina después, no
  /// pisa a la nueva; si termina antes, [_onDownloads] la ignora mientras dure
  /// [_isReconciling]. Sólo cuenta como posterior al fin una lectura que de
  /// verdad empezó (`refresh()` sale sin leer en pausa o sin servidor).
  Future<void> _reconcileOverlay() async {
    // Sin escucha el proveedor es `autoDispose` y se desharía a media lectura.
    final ProviderSubscription<ServerDownloadsState> keepAlive = ref
        .listenManual<ServerDownloadsState>(
          serverDownloadsProvider,
          (ServerDownloadsState? _, ServerDownloadsState _) {},
        );
    bool hasAbsorbed = false;
    try {
      while (mounted && !_isPaused) {
        final ServerDownloadsController notifier = ref.read(
          serverDownloadsProvider.notifier,
        );
        final int readsBefore = notifier.readsStarted;
        await notifier.refresh();
        if (!mounted) {
          return;
        }
        final ServerDownloadsState downloads = ref.read(
          serverDownloadsProvider,
        );
        if (notifier.readsStarted > readsBefore &&
            downloads.isLoaded &&
            !downloads.hasError) {
          _absorbDownloads(downloads, isPostEndRead: true);
          hasAbsorbed = true;
          return;
        }
        _reconcileFailures++;
        if (_reconcileFailures >= maxLeftoverLookupFailures) {
          _isPostEndReadOwed = true;
          return;
        }
        await _waitBeforeRetry();
      }
    } finally {
      keepAlive.close();
      _isReconciling = false;
      _isReconcileOwed = mounted && _isPaused && !hasAbsorbed;
      if (mounted && !_isPaused && !_isOverlayTickPending) {
        _scheduleOverlayRefresh();
      }
    }
  }

  /// Espera con el retroceso de los demás sondeos, por el mismo punto de
  /// programación que la página, para que las pruebas lo controlen.
  Future<void> _waitBeforeRetry() {
    final Completer<void> elapsed = Completer<void>();
    ref.read(albumPollSchedulerProvider)(
      pollBackoffDelay(_reconcileFailures),
      elapsed.complete,
    );
    return elapsed.future;
  }

  void _absorbDownloads(
    ServerDownloadsState downloads, {
    bool isPostEndRead = false,
  }) {
    if (isPostEndRead) {
      _isPostEndReadOwed = false;
    }
    _overlayNotifier.absorb(
      downloads.rows,
      _providerVideoIds().toSet(),
      isPostEndRead: isPostEndRead,
    );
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
    pageBulkIsActive: page.activeBulk?.state.isActive ?? false,
    liveCatalogVideoIds: <String>{
      for (final ExternalPageTrack track in page.tracks)
        if (track is ExternalPageTrackOnServer &&
            track.row.videoId != null &&
            hasLiveAcquisitionRows(<TrackListItem>[
              trackListItemFromResponse(track.row),
            ]))
          track.row.videoId!,
    },
  );

  // Flutter no garantiza que un `Timer` siga vivo en segundo plano: se pausa
  // el sondeo y se reanuda sólo en `resumed` (como PlaylistScreen).
  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    applyPollingLifecycle(
      state,
      ref.read(meloraShellProvider),
      pause: () {
        _isPaused = true;
        _overlayTick++;
        _isOverlayTickPending = false;
        _liveRows.pause();
        _bulkNotifier.pause();
      },
      resume: () {
        _isPaused = false;
        _liveRows.resume();
        _bulkNotifier.resume();
        if (_isReconcileOwed && !_isReconciling) {
          _isReconcileOwed = false;
          _startReconcile();
        }
        // La lista de descargas se pausa y reanuda por su cuenta: su lectura
        // al volver reengancha el sondeo de [_onDownloads].
      },
    );
  }

  /// Lote en marcha o filas que el servidor aún trabaja: lo que mantiene vivo
  /// el estado de las filas del proveedor.
  bool get _isBatchLive => _isBulkActive || _overlayNotifier.hasLiveRows;

  bool get _isBulkActive =>
      (ref.read(externalAlbumBulkProvider(header.browseId)) ?? page.activeBulk)
          ?.state
          .isActive ==
      true;

  ExternalAlbumOverlay get _overlayNotifier =>
      ref.read(externalAlbumOverlayProvider(header.browseId).notifier);

  /// Cada lectura buena de `?view=rows` actualiza las filas. El siguiente pulso
  /// no sale de aquí sino de [_onOverlayTick], que espera a que acabe su
  /// lectura; esta escucha sólo reengancha la cadena si se había parado, p. ej.
  /// cuando el propio sondeo de Descargas se recupera tras un error.
  void _onDownloads(ServerDownloadsState downloads) {
    if (!downloads.isLoaded || downloads.hasError || _isReconciling) {
      return;
    }
    _absorbDownloads(downloads, isPostEndRead: _isPostEndReadOwed);
    if (!_isOverlayTickPending) {
      _scheduleOverlayRefresh();
    }
  }

  /// 2 s sólo mientras alguna fila se hace de verdad; con todo en cola (o a la
  /// espera del tope diario), [kAlbumPollInterval].
  void _scheduleOverlayRefresh() {
    if (_isPaused || !(_isBatchLive || _isPostEndReadOwed)) {
      return;
    }
    final int tick = ++_overlayTick;
    _isOverlayTickPending = true;
    final Duration delay = _overlayNotifier.hasRunningRows
        ? kLivePollInterval
        : kAlbumPollInterval;
    ref.read(albumPollSchedulerProvider)(delay, () => _onOverlayTick(tick));
  }

  Future<void> _onOverlayTick(int tick) async {
    if (!mounted || _isPaused || tick != _overlayTick) {
      return;
    }
    _isOverlayTickPending = false;
    await ref.read(serverDownloadsProvider.notifier).refreshUnlessReading();
    if (!mounted || _isPaused || tick != _overlayTick) {
      return;
    }
    // Tras un fallo no se reprograma: manda el retroceso creciente del propio
    // sondeo de Descargas, y su próxima lectura buena reengancha la cadena.
    final ServerDownloadsState downloads = ref.read(serverDownloadsProvider);
    if (downloads.isLoaded && !downloads.hasError) {
      if (_isPostEndReadOwed) {
        _absorbDownloads(downloads, isPostEndRead: true);
      }
      _scheduleOverlayRefresh();
    }
  }

  /// Una lectura al activarse el lote, para que las filas no esperen al primer
  /// pulso (L2). Si el provider acaba de crearse ya está leyendo y no se duplica.
  void _requestFirstOverlayRead() {
    if (_hasRequestedFirstOverlayRead) {
      return;
    }
    _hasRequestedFirstOverlayRead = true;
    scheduleMicrotask(() {
      if (mounted && !_isPaused) {
        unawaited(
          ref.read(serverDownloadsProvider.notifier).refreshUnlessReading(),
        );
      }
    });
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
    final Map<String, ExternalRowOverlay> overlay = ref.watch(
      externalAlbumOverlayProvider(header.browseId),
    );
    if (_isBatchLive) {
      _requestFirstOverlayRead();
      // Solo mientras haya trabajo: el provider es `autoDispose` y sondea solo
      // mientras alguien lo escucha.
      ref.listen<ServerDownloadsState>(
        serverDownloadsProvider,
        (ServerDownloadsState? _, ServerDownloadsState next) =>
            _onDownloads(next),
      );
    } else {
      // Un lote posterior en esta misma página necesita su primera lectura.
      _hasRequestedFirstOverlayRead = false;
    }
    final bool isSaved = ref.watch(
      librarySavesControllerProvider.select(
        (LibrarySavesState saves) =>
            saves.isSavedExternal(header.browseId, rowSaysSaved: page.isSaved),
      ),
    );
    final List<TrackListItem> items = watchDownloadOverlay(ref, <TrackListItem>[
      for (final ExternalPageTrack track in tracks)
        switch (track) {
          ExternalPageTrackOnServer(:final row) => trackListItemFromResponse(
            found[row.videoId] ?? row,
          ),
          ExternalPageTrackFromProvider(:final row) => _providerItem(
            row,
            found,
            overlay[row.videoId],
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
      activeBulk: ref.watch(externalAlbumBulkProvider(header.browseId)) ??
          page.activeBulk,
    );

    return DetailScaffold(
      list: list,
      kicker: AppStrings.albumKindAlbum,
      meta: albumHeroMeta(
        artistName: header.artists.join(', '),
        year: header.year,
        songsAndMinutesSegments: songsAndMinutesFromItems(items),
      ),
      playFromRouteTarget: Routes.externalAlbum(header.browseId),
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
