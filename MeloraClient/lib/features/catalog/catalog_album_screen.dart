/// Álbum del catálogo real (M6 §6.2, §6.3, §7 paso 7): mismas piezas
/// visuales que el álbum simulado (`album_screen.dart`, D-100), con datos de
/// `ServerCatalogController` en vez del mock.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/layout_resolver.dart';
import '../../app/routing/catalog_album_route_observer.dart';
import '../../data/api/bulk_downloads_repository.dart'
    show BulkSource, BulkSourceKind;
import '../../domain/album.dart';
import '../../domain/artwork.dart';
import '../../domain/playback_context.dart';
import '../../domain/track_list.dart';
import '../../state/library_saves_controller.dart';
import '../../state/polling_lifecycle.dart';
import '../../state/server_catalog_controller.dart';
import '../../ui/strings/app_strings.dart';
import '../detail/detail_meta.dart';
import '../detail/detail_scaffold.dart';
import '../downloads/download_row_overlay.dart';
import '../downloads/list_header_refresh.dart';
import 'catalog_detail_state.dart';

class CatalogAlbumScreen extends ConsumerStatefulWidget {
  const CatalogAlbumScreen({required this.albumId, super.key});

  final String albumId;

  @override
  ConsumerState<CatalogAlbumScreen> createState() => _CatalogAlbumScreenState();
}

class _CatalogAlbumScreenState extends ConsumerState<CatalogAlbumScreen>
    with WidgetsBindingObserver, RouteAware {
  // Capturado una vez en `initState`, no releído con `ref.read` dentro de
  // `dispose` (sin precedente en el resto de `features/` para eso): la
  // instancia del notifier no cambia mientras el provider siga vivo, así
  // que guardarla aquí es suficiente para poder avisar al controlador justo
  // cuando esta pantalla deja de mirar el álbum.
  late final ServerCatalogController _catalogController;
  late ListHeaderRefresh _headerRefresh;

  @override
  void initState() {
    super.initState();
    _catalogController = ref.read(serverCatalogControllerProvider.notifier);
    WidgetsBinding.instance.addObserver(this);
    _catalogController.setAlbumPollingTarget(widget.albumId);
    _headerRefresh = _watchHeader();
    WidgetsBinding.instance.addPostFrameCallback((_) => _load());
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    // Hay que (re)suscribirse en cada llamada, no solo la primera vez: es
    // la forma estándar de `RouteAware` (ver sus propios ejemplos), y
    // `RouteObserver.subscribe` ya es un no-op si la ruta no ha cambiado
    // (guarda un `Set`, no vuelve a avisar `didPush`).
    final ModalRoute<Object?>? route = ModalRoute.of(context);
    if (route != null) {
      catalogAlbumRouteObserver.subscribe(this, route);
    }
  }

  @override
  void didUpdateWidget(covariant CatalogAlbumScreen oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.albumId != widget.albumId) {
      _catalogController.setAlbumPollingTarget(widget.albumId);
      _headerRefresh.dispose();
      _headerRefresh = _watchHeader();
      _load();
    }
  }

  // ADR-0009 §1, defecto "Queued eterno": si esta pantalla sigue montada
  // debajo de un `push` a otro álbum, ni `build` ni `didChangeDependencies`
  // vuelven a ejecutarse solo por volver a ser la visible (Flutter cachea
  // el widget de la página de la ruta y lo reutiliza). `didPopNext` es la
  // única señal fiable de que ha vuelto: hay que reclamar el objetivo de
  // sondeo tal como lo haría un `initState`/`didUpdateWidget` propios, y
  // recargar para que la foto que se ve no sea la del álbum que tapaba a
  // este (el estado de detalle es compartido por todas las pantallas de
  // álbum del catálogo).
  @override
  void didPopNext() {
    _catalogController.setAlbumPollingTarget(widget.albumId);
    _load();
  }

  // ADR-0009 §1, regla de higiene 2: Flutter no garantiza que un `Timer`
  // siga vivo en segundo plano, así que el sondeo no se apoya en eso --se
  // pausa explícitamente aquí y se reanuda solo en `resumed`.
  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    applyPollingLifecycle(
      state,
      ref.read(meloraShellProvider),
      pause: _catalogController.pauseAlbumPolling,
      resume: _catalogController.resumeAlbumPolling,
    );
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    catalogAlbumRouteObserver.unsubscribe(this);
    _headerRefresh.dispose();
    // El objetivo de sondeo es un recurso **compartido** entre pantallas de
    // álbum (ADR-0009 §1): esta sólo puede borrarlo si todavía es la dueña.
    // `didPopNext` se dispara al reaparecer *antes* de que la pantalla que
    // tapaba a esta llegue a desecharse de verdad (su `dispose` es
    // asíncrono, al terminar la animación de salida) -- sin esta guarda, ese
    // `dispose` tardío pisaría con `null` el objetivo que la pantalla
    // reaparecida ya había reclamado, resucitando el mismo "Queued" eterno
    // que esto corrige.
    if (_catalogController.polledAlbumId == widget.albumId) {
      _catalogController.setAlbumPollingTarget(null);
    }
    super.dispose();
  }

  /// M19 C5b: un lote de este álbum o una fila suya que cambia relee la
  /// cabecera (`active_bulk`), que el almacén no recalcula.
  ListHeaderRefresh _watchHeader() {
    final String albumId = widget.albumId;
    return ListHeaderRefresh(
      ref: ref,
      source: BulkSource(kind: BulkSourceKind.album, id: albumId),
      items: () =>
          ref
              .read(serverCatalogControllerProvider)
              .albumDetailTrackList
              ?.items ??
          const <TrackListItem>[],
      onRefresh: () {
        // El hueco del detalle es compartido: con otro álbum pedido después,
        // el de esta pantalla ya no es el que se pinta.
        if (_catalogController.requestedAlbumId == albumId) {
          _load();
        }
      },
    );
  }

  void _load() => ref
      .read(serverCatalogControllerProvider.notifier)
      .loadAlbum(widget.albumId);

  @override
  Widget build(BuildContext context) {
    final ServerCatalogState state = ref.watch(serverCatalogControllerProvider);

    return switch (state.albumDetailStatus) {
      CatalogDetailStatus.idle ||
      CatalogDetailStatus.loading => const CatalogDetailLoadingView(),
      CatalogDetailStatus.error => CatalogDetailFailureView(
        code: state.albumDetailError,
        notFoundIcon: Icons.album_outlined,
        notFoundTitle: AppStrings.albumNotFound,
        onRetry: _load,
      ),
      CatalogDetailStatus.loaded => _Loaded(
        album: state.albumDetailAlbum!,
        list: state.albumDetailTrackList!,
        canSave: state.albumDetailCanSave,
        rowSaysSaved: state.albumDetailIsSaved,
      ),
    };
  }
}

class _Loaded extends ConsumerWidget {
  const _Loaded({
    required this.album,
    required this.list,
    required this.canSave,
    required this.rowSaysSaved,
  });

  final Album album;
  final TrackList list;

  /// El servidor anunció `save_album` (M10 §2.2.5): sin él no hay botón.
  final bool canSave;

  /// `user_state.is_saved` de la página; un override del controlador manda.
  final bool rowSaysSaved;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final bool isSaved = ref.watch(
      librarySavesControllerProvider.select(
        (LibrarySavesState saves) =>
            saves.savedAlbumOverrides[album.id] ?? rowSaysSaved,
      ),
    );
    final List<TrackListItem> items = watchDownloadOverlay(ref, list.items);
    final TrackList shownList = list.copyWith(items: items);
    return DetailScaffold(
      list: shownList,
      kicker: albumKindKicker(album.kind),
      meta: albumHeroMeta(
        artistName: album.artistName,
        year: album.year,
        songsAndMinutesSegments: songsAndMinutesFromItems(items),
      ),
      coverArtwork: Artwork(id: album.artworkId),
      playbackContext: PlaybackContext.album(album.id),
      showDisabledDownloadScaffold: true,
      extraButtons: <Widget>[
        if (canSave)
          HeroSquareButton(
            icon: isSaved
                ? Icons.library_add_check_rounded
                : Icons.library_add_outlined,
            // Dice el estado, no la acción: en escritorio es la etiqueta del
            // botón y un botón resaltado que dijera "Remove" confundiría.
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
                    ? saves.unsaveAlbum(album.id)
                    : saves.saveAlbum(album.id),
              );
            },
          ),
      ],
      emptyMessage: AppStrings.albumEmpty,
    );
  }
}
