/// Artista del catálogo real (M6 §6.2, §6.3, §7 paso 7): mismas piezas
/// visuales que el artista simulado (`artist_screen.dart`, D-100), con datos
/// de `ServerCatalogController` en vez del mock.
///
/// D-99 (verificado contra el código, corrección 2026-09-28): los oyentes
/// mensuales ya se retiraron en M0 y "Similar artists" se oculta solo con la
/// lista vacía -- esta pantalla es hero + nombre + la lista de pistas del
/// artista (siempre vacía en M6: ningún endpoint la da todavía, §4.1) + el
/// grid de Albums.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/routing/desktop_history.dart';
import '../../app/routing/routes.dart';
import '../../data/api/mixes_repository.dart' show RadioEntryKind;
import '../../data/api/search_responses.dart' show ExternalArtistOnServer;
import '../../domain/album.dart';
import '../../domain/artist.dart';
import '../../domain/playback_context.dart';
import '../../domain/track.dart';
import '../../domain/track_list.dart';
import '../../state/library_saves_controller.dart';
import '../../state/server_catalog_controller.dart';
import '../../ui/strings/app_strings.dart';
import '../detail/artist_sections.dart';
import '../detail/detail_meta.dart';
import '../detail/detail_scaffold.dart';
import '../detail/go_to_radio.dart' show startRadioFrom;
import '../detail/hero_more_menu.dart';
import '../search/external_artist_on_server_section.dart';
import 'catalog_detail_state.dart';

class CatalogArtistScreen extends ConsumerStatefulWidget {
  const CatalogArtistScreen({required this.artistId, super.key});

  final String artistId;

  @override
  ConsumerState<CatalogArtistScreen> createState() =>
      _CatalogArtistScreenState();
}

class _CatalogArtistScreenState extends ConsumerState<CatalogArtistScreen> {
  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _load());
  }

  @override
  void didUpdateWidget(covariant CatalogArtistScreen oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.artistId != widget.artistId) {
      _load();
    }
  }

  /// El resolutor salta una sola vez por artista a la página viva.
  bool _hasRedirected = false;

  void _load() {
    _hasRedirected = false;
    ref
        .read(serverCatalogControllerProvider.notifier)
        .loadArtist(widget.artistId);
  }

  /// `replace` y no `push`: Atrás no debe caer en este resolutor vacío.
  void _redirectToLivePage(String browseId) {
    _hasRedirected = true;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) {
        final String target = Routes.externalArtist(browseId);
        ref.read(desktopHistoryProvider.notifier).replaceCurrent(target);
        context.replace(target);
      }
    });
  }

  @override
  Widget build(BuildContext context) {
    final ServerCatalogState state = ref.watch(serverCatalogControllerProvider);

    // El estado es global: antes de que `_load` lo pise puede traer otro
    // artista, así que el canal sólo vale si es el de esta ruta: el id pedido,
    // o un artista fusionado en el cargado (`redirected_from`).
    final String? browseId = state.browseIdForRoute(widget.artistId);
    if (state.artistDetailStatus == CatalogDetailStatus.loaded &&
        browseId != null) {
      if (!_hasRedirected) {
        _redirectToLivePage(browseId);
      }
      return const CatalogDetailLoadingView();
    }

    return switch (state.artistDetailStatus) {
      CatalogDetailStatus.idle ||
      CatalogDetailStatus.loading => const CatalogDetailLoadingView(),
      CatalogDetailStatus.error => CatalogDetailFailureView(
        code: state.artistDetailError,
        notFoundIcon: Icons.person_outline,
        notFoundTitle: AppStrings.artistNotFound,
        onRetry: _load,
      ),
      CatalogDetailStatus.loaded => _Loaded(
        artist: state.artistDetailArtist!,
        albums: state.artistDetailAlbums ?? const <Album>[],
        onYourServer: state.artistDetailOnServer,
        canFollow: state.artistDetailCanFollow,
        rowSaysFollowed: state.artistDetailIsFollowed,
      ),
    };
  }
}

class _Loaded extends ConsumerWidget {
  const _Loaded({
    required this.artist,
    required this.albums,
    required this.onYourServer,
    required this.canFollow,
    required this.rowSaysFollowed,
  });

  final Artist artist;
  final List<Album> albums;

  /// Pistas del artista en el servidor; los álbumes salen de [albums] (la
  /// lista completa del catálogo), no de aquí.
  final ExternalArtistOnServer? onYourServer;

  /// El servidor anunció `follow_artist` (M10 §2.2.5): sin él no hay botón.
  final bool canFollow;

  /// `user_state.is_followed` de la página; un override del controlador manda.
  final bool rowSaysFollowed;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final bool isFollowed = ref.watch(
      librarySavesControllerProvider.select(
        (LibrarySavesState saves) =>
            saves.followedArtistOverrides[artist.id] ?? rowSaysFollowed,
      ),
    );
    // Ningún endpoint de M6 da la lista de pistas de un artista (§4.1): la
    // sección de canciones sale vacía y `DetailScaffold` no dibuja nada en
    // su lugar (mismo comportamiento que el mock cuando `topTrackIds` está
    // vacío -- no hace falta un `emptyMessage` que el mock tampoco pasa).
    final TrackList list = TrackList(
      id: artist.id,
      kind: TrackListKind.artist,
      title: artist.name,
      artworkId: artist.artworkId,
      items: const <TrackListItem>[],
      summary: const TrackListDownloadSummary(
        total: 0,
        available: 0,
        downloading: 0,
        queued: 0,
        needsPick: 0,
        failed: 0,
        cancelled: 0,
      ),
      supportsBulkDownload: false,
    );

    return DetailScaffold(
      list: list,
      kicker: AppStrings.detailKindArtist,
      meta: artistHeroMeta(albumCount: albums.length, songCount: 0),
      coverArtworkId: artist.artworkId,
      circleCover: true,
      playbackContext: PlaybackContext.artist(artist.id),
      rowSubtitle: (Track track) => track.albumName ?? track.artistName,
      showDisabledDownloadScaffold: true,
      extraButtons: <Widget>[
        if (canFollow)
          HeroSquareButton(
            icon: isFollowed
                ? Icons.how_to_reg_rounded
                : Icons.person_add_alt_1_outlined,
            // Dice el estado, no la acción (como el artista simulado).
            tooltip: isFollowed
                ? AppStrings.artistFollowingState
                : AppStrings.artistFollow,
            active: isFollowed,
            // El controlador revierte y avisa si la escritura falla.
            onPressed: () {
              final LibrarySavesController saves = ref.read(
                librarySavesControllerProvider.notifier,
              );
              unawaited(
                isFollowed
                    ? saves.unfollowArtist(artist.id)
                    : saves.followArtist(artist.id),
              );
            },
          ),
        // Esta pantalla es siempre de catálogo; la página viva de un artista
        // catalogado ofrece la misma radio (M23c E3).
        HeroMoreButton(
          menuTitle: artist.name,
          actions: <HeroMenuAction>[
            HeroMenuAction(
              label: AppStrings.actionGoToRadio,
              onSelected: () => unawaited(
                startRadioFrom(
                  context,
                  ref,
                  entryKind: RadioEntryKind.artist,
                  entryId: artist.id,
                ),
              ),
            ),
          ],
        ),
      ],
      leadingSections: <Widget>[
        if (onYourServer case final ExternalArtistOnServer onServer)
          ExternalArtistOnServerSection(
            onYourServer: onServer,
            artistId: artist.id,
            artistName: artist.name,
            showAlbums: false,
          ),
      ],
      extraSections: <Widget>[
        DiscographySection(albums: albums, routeFor: Routes.albumPage),
        // Página de reserva (D-212, desviación §8.7): sin "Similar artists".
      ],
    );
  }
}
