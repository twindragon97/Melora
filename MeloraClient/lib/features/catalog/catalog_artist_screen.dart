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

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/routing/routes.dart';
import '../../domain/album.dart';
import '../../domain/artist.dart';
import '../../domain/artwork.dart';
import '../../domain/playback_context.dart';
import '../../domain/track.dart';
import '../../domain/track_list.dart';
import '../../state/server_catalog_controller.dart';
import '../../ui/strings/app_strings.dart';
import '../detail/artist_sections.dart';
import '../detail/detail_meta.dart';
import '../detail/detail_scaffold.dart';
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

  void _load() => ref
      .read(serverCatalogControllerProvider.notifier)
      .loadArtist(widget.artistId);

  @override
  Widget build(BuildContext context) {
    final ServerCatalogState state = ref.watch(serverCatalogControllerProvider);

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
      ),
    };
  }
}

class _Loaded extends StatelessWidget {
  const _Loaded({required this.artist, required this.albums});

  final Artist artist;
  final List<Album> albums;

  @override
  Widget build(BuildContext context) {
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
      coverArtwork: Artwork(id: artist.artworkId),
      circleCover: true,
      playbackContext: PlaybackContext.artist(artist.id),
      rowSubtitle: (Track track) => track.albumName ?? track.artistName,
      showDisabledDownloadScaffold: true,
      extraButtons: <Widget>[
        const HeroSquareButton(
          icon: Icons.person_add_alt_1_outlined,
          tooltip: AppStrings.artistFollow,
          onPressed: null,
          disabledReason: AppStrings.catalogFollowDisabledHint,
        ),
      ],
      extraSections: <Widget>[
        DiscographySection(
          albums: albums,
          artworkFor: (String id) => Artwork(id: id),
          routeFor: Routes.catalogAlbum,
        ),
        // D-99: el catálogo real de M6 nunca produce artistas similares.
        // Se pasa la lista vacía en vez de omitir la sección, como hace el
        // mock: es la sección la que decide ocultarse, no esta pantalla.
        SimilarArtistsSection(
          artists: const <Artist>[],
          artworkFor: (String id) => Artwork(id: id),
          routeFor: Routes.catalogArtist,
        ),
      ],
    );
  }
}
