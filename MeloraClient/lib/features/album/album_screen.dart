/// Vista única de álbum (`unified-album-view.md` §4): una pantalla para el
/// álbum del servidor, su copia y el de YouTube Music en vivo, sobre el
/// `DetailScaffold` que ya comparten móvil y escritorio.
///
/// Guardar, «Download all» y el contexto de escucha se reparten por el tipo de
/// la referencia canónica (`ytm:` o UUID); la decisión de fuente es del
/// servidor. C-D los refinará.
library;

import 'dart:async';
import 'dart:math' show max;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/layout_resolver.dart';
import '../../app/routing/album_route_observer.dart';
import '../../app/routing/desktop_history.dart';
import '../../app/routing/routes.dart';
import '../../app/theme/melora_shell.dart';
import '../../data/api/album_page.dart';
import '../../data/api/bulk_downloads_repository.dart'
    show BulkSource, BulkSourceKind;
import '../../data/api/downloads_responses.dart' show RequestDownloadResponse;
import '../../data/api/catalog_responses.dart'
    show DownloadSummaryResponse, TrackListItemResponse;
import '../../data/api/external_page_repository.dart';
import '../../data/api/library_saves_repository.dart'
    show LibrarySavesErrorCode;
import '../../data/api/mixes_repository.dart' show RadioEntryKind;
import '../../data/api/search_responses.dart';
import '../../domain/playback_context.dart';
import '../../domain/track.dart' show Availability;
import '../../domain/track_list.dart';
import '../../domain/user.dart' show Permission;
import '../../state/external_album_bulk.dart';
import '../../state/external_album_live_rows.dart';
import '../../state/external_page_providers.dart';
import '../../state/library_saves_controller.dart';
import '../../state/polling_lifecycle.dart';
import '../../state/saved_albums_controller.dart';
import '../../state/session_controller.dart';
import '../../ui/empty_state.dart';
import '../../ui/error_state.dart';
import '../../ui/strings/app_strings.dart';
import '../catalog/catalog_detail_state.dart';
import '../detail/detail_meta.dart';
import '../detail/detail_scaffold.dart';
import '../detail/go_to_radio.dart' show startRadioFrom;
import '../detail/hero_more_menu.dart';
import '../downloads/download_row_overlay.dart' show watchDownloadOverlay;
import '../downloads/list_header_refresh.dart';
import '../search/external_page_state_view.dart';
import 'album_row_items.dart';

const String _youtubeMusicRefPrefix = 'ytm:';

/// Lo que el servidor contestó a Download o Cancelar sobre una fila de esta
/// pantalla, pintado al momento. [response] nulo es una cancelación; [from] es
/// la disponibilidad de antes de la primera acción, para mover el resumen.
typedef _AppliedDownloadResult = ({
  // Consultas de filas pedidas al aplicar el resultado: sólo una pedida
  // después (o por la propia acción) trae un estado posterior a ella.
  int lookupsRequested,
  int pagesRequested,
  Availability from,
  Availability to,
  RequestDownloadResponse? response,
});

class AlbumScreen extends ConsumerStatefulWidget {
  const AlbumScreen({required this.albumRef, super.key});

  /// Referencia pedida: `ytm:MPREb_…` o UUID (§1.1).
  final String albumRef;

  @override
  ConsumerState<AlbumScreen> createState() => _AlbumScreenState();
}

class _AlbumScreenState extends ConsumerState<AlbumScreen> with RouteAware {
  // Observador de la pila donde vive esta pantalla; `null` si no tiene.
  RouteObserver<ModalRoute<void>>? _observer;

  // La sustitución de ruta ocurre una sola vez por pantalla (§4.2).
  bool _hasRedirected = false;

  // Última página buena mostrada para esta referencia (C-3).
  AlbumPage? _lastGoodPage;

  // Usuario de esa página: trae datos por usuario (guardado, lote), así que no
  // se enseña a otro si su propia lectura falla.
  String? _lastGoodUserId;

  // Usuario con el que la lectura quedó resuelta por última vez: el valor que
  // conserva una relectura en curso es de ese usuario, no del actual.
  String? _settledUserId;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final ModalRoute<Object?>? route = ModalRoute.of(context);
    if (route != null) {
      _observer = albumRouteObserverFor(context)?..subscribe(this, route);
    }
  }

  @override
  void didUpdateWidget(covariant AlbumScreen oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.albumRef != widget.albumRef) {
      _hasRedirected = false;
      _lastGoodPage = null;
    }
  }

  // Volver a esta pantalla tras otra página relee guardado y descargas.
  @override
  void didPopNext() => _reload();

  @override
  void dispose() {
    _observer?.unsubscribe(this);
    super.dispose();
  }

  void _reload() => ref.invalidate(albumPageProvider(widget.albumRef));

  /// Sin animación ni aviso: es la misma página con otra dirección (ui-feedback).
  void _replaceWithCanonical(String canonicalRef) {
    _hasRedirected = true;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) {
        return;
      }
      final String target = Routes.albumPage(canonicalRef);
      ref.read(desktopHistoryProvider.notifier).replaceCurrent(target);
      context.replace(target);
    });
  }

  @override
  Widget build(BuildContext context) {
    final String? userId = ref.watch(
      sessionControllerProvider.select((SessionState s) => s.user?.id),
    );
    if (userId != _lastGoodUserId) {
      _lastGoodPage = null;
      _lastGoodUserId = userId;
    }
    final AsyncValue<ExternalPageResult<AlbumPage>> async = ref.watch(
      albumPageProvider(widget.albumRef),
    );
    // Una relectura (descargar todo, volver a la pantalla) conserva la página
    // anterior mientras llega la nueva: sin parpadeo de carga.
    if (!async.isLoading) {
      _settledUserId = userId;
    }
    if (async.isLoading && _settledUserId != userId) {
      return const CatalogDetailLoadingView();
    }
    final ExternalPageResult<AlbumPage>? held = async.value;
    // Una lectura que lanza deja el valor anterior, que puede ser de otro usuario.
    final ExternalPageResult<AlbumPage>? shown =
        held != null && pageBelongsToOtherUser(held, userId) ? null : held;
    if (shown != null) {
      return switch (shown) {
        ExternalPageSuccess<AlbumPage>(:final page) => _fromPage(page),
        ExternalPageFailure<AlbumPage>(:final error) =>
          _lastGoodPage != null ? _fromPage(_lastGoodPage!) : _fromError(error),
      };
    }
    return async is AsyncError
        ? _unavailable(AppStrings.catalogServerUnavailable)
        : const CatalogDetailLoadingView();
  }

  Widget _fromPage(AlbumPage page) {
    final AlbumPageHeader? header = page.album;
    final bool isUsable =
        page.externalStatus == ExternalStatus.ok && header != null;
    if (isUsable && header.canonicalRef == widget.albumRef) {
      _lastGoodPage = page;
    } else if (isUsable == false && _lastGoodPage != null) {
      // Una relectura fallida (cuota, proveedor caído) no quita la página que
      // ya se está viendo.
      return _fromPage(_lastGoodPage!);
    }
    if (!isUsable) {
      return _unavailable(
        page.externalStatus == ExternalStatus.rateLimited
            ? AppStrings.externalAlbumRateLimited
            : AppStrings.externalAlbumUnavailable,
      );
    }
    if (header.canonicalRef != widget.albumRef) {
      if (!_hasRedirected) {
        _replaceWithCanonical(header.canonicalRef);
      }
      return const CatalogDetailLoadingView();
    }
    return _Loaded(header: header, page: page, onReload: _reload);
  }

  Widget _fromError(ExternalPageError error) {
    return switch (error) {
      // Pedirlo otra vez no crea el álbum ni arregla una referencia mal formada.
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
      ExternalPageError.invalidResponse => _unavailable(
        AppStrings.catalogServerUnavailable,
      ),
    };
  }

  Widget _unavailable(String title) => ExternalPageStateView(
    builder: (MeloraShell shell) => ErrorState(
      icon: Icons.cloud_off,
      title: title,
      shell: shell,
      onRetry: _reload,
    ),
  );
}

class _Loaded extends ConsumerStatefulWidget {
  const _Loaded({
    required this.header,
    required this.page,
    required this.onReload,
  });

  final AlbumPageHeader header;
  final AlbumPage page;
  final VoidCallback onReload;

  @override
  ConsumerState<_Loaded> createState() => _LoadedState();
}

class _LoadedState extends ConsumerState<_Loaded> with WidgetsBindingObserver {
  late final ListHeaderRefresh _headerRefresh;

  /// Resultado de Download/Cancelar por `track_id` (ui-feedback: la fila
  /// responde sin esperar al canal ni a otra lectura). Por pantalla y sobre la
  /// página: se descarta cuando llega una página o una consulta de filas nueva,
  /// que ya traen ese estado, y el almacén de descargas se superpone después.
  final Map<String, _AppliedDownloadResult> _applied =
      <String, _AppliedDownloadResult>{};

  /// Las filas que se pintan ahora, para saber de qué estado parte cada acción.
  List<TrackListItem> _shownItems = const <TrackListItem>[];

  AlbumPageHeader get header => widget.header;
  AlbumPage get page => widget.page;

  /// Clave de las filas vivas y del lote: sólo si hay `browse_id`. Un álbum
  /// sólo del servidor no tiene filas de proveedor que sondear.
  String? get _browseId => header.browseId;

  bool get _isYoutubeMusicRef =>
      header.canonicalRef.startsWith(_youtubeMusicRefPrefix);

  ExternalAlbumLiveRows? get _liveRows {
    final String? browseId = _browseId;
    return browseId == null
        ? null
        : ref.read(externalAlbumLiveRowsProvider(browseId).notifier);
  }

  ExternalAlbumBulk? get _bulkNotifier {
    final String? browseId = _browseId;
    return browseId == null
        ? null
        : ref.read(externalAlbumBulkProvider(browseId).notifier);
  }

  @override
  void initState() {
    super.initState();
    _bulkNotifier?.track(page.activeBulk);
    _headerRefresh = ListHeaderRefresh(
      ref: ref,
      source: _bulkSource,
      // Mismas filas que pinta `build`: la clave de almacén de una fila
      // sustituida por la del catálogo es `track|id|variante`, no `external|vid`.
      items: () {
        final String? browseId = _browseId;
        final Map<String, TrackListItemResponse> found = browseId == null
            ? const <String, TrackListItemResponse>{}
            : ref.read(externalAlbumLiveRowsProvider(browseId));
        return <TrackListItem>[
          for (final ExternalPageTrack track in page.items)
            _pageItem(track, found),
        ];
      },
      // Con canal propio, lote y filas por `lookup`; sin él, se relee la página.
      onRefresh: () {
        final ExternalAlbumBulk? bulk = _bulkNotifier;
        if (bulk == null) {
          widget.onReload();
          return;
        }
        bulk.refresh();
        _liveRows?.reread();
      },
    );
    _watchRows();
    WidgetsBinding.instance.addObserver(this);
  }

  @override
  void didUpdateWidget(_Loaded oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (!identical(oldWidget.page, widget.page)) {
      // Una página pedida antes de la acción puede llegar después de su
      // respuesta con la fila de antes: no la deshace. En un álbum sólo del
      // servidor nada más la restauraría (Download no escribe en el almacén).
      final int order = albumPageRequestOrder(widget.page);
      _applied.removeWhere(
        (_, _AppliedDownloadResult applied) => applied.pagesRequested < order,
      );
    }
    _watchRows();
  }

  void _onCatalogDownloadResult(CatalogDownloadRequest? request) {
    if (request == null) {
      return;
    }
    final TrackListItem? shown = _shownItems
        .where((TrackListItem item) => item.track.id == request.trackId)
        .firstOrNull;
    if (shown == null) {
      return;
    }
    final RequestDownloadResponse? response = request.response;
    if (response == null && !request.wasCancelled) {
      return;
    }
    setState(() {
      // El almacén de filas vivas ya pidió (y contó) la consulta que provoca
      // esta misma acción: su escucha se registró antes que la de esta
      // pantalla, y una prueba lo fija. Esa consulta es posterior a la acción.
      _applied[request.trackId] = (
        lookupsRequested: _lookupsRequestedFor(request.trackId),
        pagesRequested: albumPagesRequested,
        from: _applied[request.trackId]?.from ?? shown.availability,
        to: response?.rowAvailability ?? Availability.notAvailable,
        response: response,
      );
    });
  }

  // Si el almacén no vigila esa pista no pidió consulta alguna por la acción: la
  // que cuenta como posterior es la que ella provoque, no una ya en vuelo.
  int _lookupsRequestedFor(String trackId) {
    final ExternalAlbumLiveRows? liveRows = _liveRows;
    if (liveRows == null) {
      return 0;
    }
    return liveRows.lookupsRequested + (liveRows.watchesTrack(trackId) ? 0 : 1);
  }

  TrackListItem _withAppliedResult(TrackListItem item) {
    final _AppliedDownloadResult? applied = _applied[item.track.id];
    if (applied == null) {
      return item;
    }
    final Set<Permission> permissions = ref
        .read(sessionControllerProvider)
        .permissions;
    final RequestDownloadResponse? response = applied.response;
    return response == null
        ? albumItemAfterCancel(item, permissions)
        : albumItemAfterDownload(item, response, permissions);
  }

  void _watchRows() => _liveRows?.watch(
    <String>[
      for (final ExternalPageTrack track in page.items)
        if (track is ExternalPageTrackFromProvider) track.row.videoId,
    ],
    catalogRows: <String, String>{
      for (final ExternalPageTrack track in page.items)
        if (track is ExternalPageTrackOnServer && track.row.videoId != null)
          track.row.videoId!: track.row.track.id,
    },
  );

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    applyPollingLifecycle(
      state,
      ref.read(meloraShellProvider),
      pause: () {
        _liveRows?.pause();
        _bulkNotifier?.pause();
      },
      resume: () {
        _liveRows?.resume();
        _bulkNotifier?.resume();
      },
    );
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _headerRefresh.dispose();
    super.dispose();
  }

  BulkSource get _bulkSource => _isYoutubeMusicRef
      ? BulkSource(kind: BulkSourceKind.externalAlbum, id: header.browseId!)
      : BulkSource(kind: BulkSourceKind.album, id: header.albumId!);

  PlaybackContext get _playbackContext => _isYoutubeMusicRef
      ? PlaybackContext.externalAlbum(
          browseId: header.browseId!,
          title: header.title,
        )
      : PlaybackContext.album(header.albumId!);

  TrackListItem _pageItem(
    ExternalPageTrack track,
    Map<String, TrackListItemResponse> found,
  ) => switch (track) {
    ExternalPageTrackOnServer(:final row) => albumOnServerItem(row, found),
    ExternalPageTrackFromProvider(:final row) => albumProviderItem(row, found),
  };

  @override
  Widget build(BuildContext context) {
    final String? browseId = _browseId;
    final Map<String, TrackListItemResponse> found = browseId == null
        ? const <String, TrackListItemResponse>{}
        : ref.watch(externalAlbumLiveRowsProvider(browseId));
    if (browseId != null) {
      ref.listen<Map<String, TrackListItemResponse>>(
        externalAlbumLiveRowsProvider(browseId),
        (_, _) {
          // Una consulta pedida antes que la acción puede aterrizar después de
          // su respuesta con la fila de antes: no la deshace (ui-feedback,
          // regla 3). Sólo manda una pedida después.
          final int landed = _liveRows?.lastLandedLookup ?? 0;
          _applied.removeWhere(
            (_, _AppliedDownloadResult applied) =>
                applied.lookupsRequested <= landed,
          );
        },
      );
    }
    ref.listen<CatalogDownloadRequest?>(
      catalogDownloadRequestedProvider,
      (_, CatalogDownloadRequest? next) => _onCatalogDownloadResult(next),
    );
    final bool isSaved = _watchIsSaved();
    // El resultado aplicado va antes del almacén: si éste tiene un estado más
    // reciente, manda.
    final List<TrackListItem> items = _shownItems =
        watchDownloadOverlay(ref, <TrackListItem>[
          for (final ExternalPageTrack track in page.items)
            _withAppliedResult(_pageItem(track, found)),
        ]);
    final Set<String> inertIds = <String>{
      for (final ExternalPageTrack track in page.items)
        if (track is ExternalPageTrackFromProvider &&
            !found.containsKey(track.row.videoId))
          track.row.videoId,
    };
    final TrackList list = TrackList(
      id: header.canonicalRef,
      kind: TrackListKind.album,
      title: header.title,
      items: items,
      summary: _summary(items),
      supportsBulkDownload: page.supportsBulkDownload,
      bulkSource: _bulkSource,
      // El lote adoptado o sondeado manda sobre el de la página, que es la
      // foto del momento de abrirla.
      activeBulk: browseId == null
          ? page.activeBulk
          : ref.watch(externalAlbumBulkProvider(browseId)) ?? page.activeBulk,
    );

    return DetailScaffold(
      list: list,
      kicker: AppStrings.albumKindAlbum,
      coverArtworkId: header.artwork?.artworkId,
      meta: albumHeroMeta(
        artistName: header.artistNames,
        year: header.year,
        songsAndMinutesSegments: songsAndMinutesFromItems(items),
      ),
      playFromRouteTarget: Routes.albumPage(header.canonicalRef),
      playbackContext: _playbackContext,
      inertTrackIds: inertIds,
      extraButtons: <Widget>[
        if (page.canSaveAlbum)
          HeroSquareButton(
            icon: isSaved
                ? Icons.library_add_check_rounded
                : Icons.library_add_outlined,
            // Dice el estado, no la acción.
            tooltip: isSaved
                ? AppStrings.albumSavedState
                : AppStrings.albumSaveShort,
            active: isSaved,
            onPressed: () => _toggleSaved(isSaved),
          ),
        // Sólo catálogo (D-323): la condición es tener id de catálogo que
        // sembrar, sea cual sea la ref. El servidor da ref `ytm:` a todo álbum
        // con browse_id aunque también esté catalogado; uno sólo externo
        // tiene `albumId` null y no ofrece menú.
        if (header.albumId != null)
          HeroMoreButton(
            menuTitle: header.title,
            actions: <HeroMenuAction>[
              HeroMenuAction(
                label: AppStrings.actionGoToRadio,
                onSelected: () => unawaited(
                  startRadioFrom(
                    context,
                    ref,
                    entryKind: RadioEntryKind.album,
                    entryId: header.albumId!,
                  ),
                ),
              ),
            ],
          ),
      ],
      emptyMessage: AppStrings.albumEmpty,
    );
  }

  bool _watchIsSaved() {
    return ref.watch(
      librarySavesControllerProvider.select(
        (LibrarySavesState saves) => _isYoutubeMusicRef
            ? saves.isSavedExternal(
                header.browseId!,
                rowSaysSaved: page.isSaved,
              )
            : saves.savedAlbumOverrides[header.albumId!] ?? page.isSaved,
      ),
    );
  }

  // El controlador revierte y avisa si la escritura falla.
  void _toggleSaved(bool isSaved) {
    final LibrarySavesController saves = ref.read(
      librarySavesControllerProvider.notifier,
    );
    final Future<LibrarySavesErrorCode?> write;
    if (_isYoutubeMusicRef) {
      final String browseId = header.browseId!;
      write = isSaved
          ? saves.unsaveExternalAlbum(browseId)
          : saves.saveExternalAlbum(browseId);
    } else {
      final String albumId = header.albumId!;
      write = isSaved ? saves.unsaveAlbum(albumId) : saves.saveAlbum(albumId);
    }
    unawaited(_reloadLibraryAfterSave(write, wasSaved: isSaved));
  }

  /// Un álbum recién guardado aún no está en la lista de la Biblioteca (quitarlo
  /// sí se refleja al momento por el override): se relee en silencio, sin
  /// tocar `hasLoaded`, para que aparezca al volver.
  Future<void> _reloadLibraryAfterSave(
    Future<LibrarySavesErrorCode?> write, {
    required bool wasSaved,
  }) async {
    // El controlador es global: se lee antes de esperar para que guardar y
    // salir de la pantalla no se salte la relectura de la Biblioteca.
    final SavedAlbumsController savedAlbums = ref.read(
      savedAlbumsControllerProvider.notifier,
    );
    final LibrarySavesErrorCode? failure = await write;
    if (wasSaved || failure != null) {
      return;
    }
    await savedAlbums.reload();
  }

  /// Contadores del servidor (§2.3). Sólo `matching` se cuenta en las filas: el
  /// contrato no lo trae y el servidor lo suma dentro de `queued`.
  TrackListDownloadSummary _summary(List<TrackListItem> items) {
    final DownloadSummaryResponse? server = page.downloadSummary;
    // Con filas vivas el resumen del servidor es la foto de abrir la página y
    // no se relee al acabar una descarga: se cuenta lo que se pinta.
    if (server == null || _browseId != null) {
      return TrackListDownloadSummary.from(items);
    }
    // Las acciones aplicadas al momento mueven los contadores del servidor.
    TrackListDownloadSummary counted = TrackListDownloadSummary(
      total: server.total,
      available: server.available,
      downloading: server.downloading,
      queued: server.queued,
      needsPick: server.needsPick,
      failed: server.failed,
      cancelled: server.cancelled,
    );
    for (final _AppliedDownloadResult applied in _applied.values) {
      counted = summaryAfterAvailabilityChange(
        summary: counted,
        from: applied.from,
        to: applied.to,
      );
    }
    final int matching = items
        .where((TrackListItem i) => i.availability == Availability.matching)
        .length;
    return TrackListDownloadSummary(
      total: counted.total,
      available: counted.available,
      downloading: counted.downloading,
      queued: max(0, counted.queued - matching),
      needsPick: counted.needsPick,
      failed: counted.failed,
      cancelled: counted.cancelled,
      matching: matching,
    );
  }
}
