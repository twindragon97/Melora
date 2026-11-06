/// Artista del proveedor externo (M7 C11, §3.2): se abre desde una fila de
/// artista de la búsqueda que el servidor aún no tiene, o desde "similares" de
/// otra página externa.
///
/// Misma plantilla que `external_album_screen.dart` (C10). Seguir sólo si el
/// servidor anuncia `follow_artist` (M10 C19, D-203), por `browse_id`; sin
/// reproducir todo ni aleatorio, y sin imagen (placeholder de D-143). Los `singles` van dentro de
/// "Discography", después de los álbumes (D-158).
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/routing/routes.dart';
import '../../data/api/catalog_responses.dart' show TrackListItemResponse;
import '../../data/api/external_page_repository.dart';
import '../../data/api/mixes_repository.dart' show RadioEntryKind;
import '../../data/api/search_responses.dart';
import '../../domain/album.dart';
import '../../domain/artist.dart';
import '../../domain/track_list.dart';
import '../../state/external_artist_rows.dart';
import '../../state/external_page_providers.dart';
import '../../state/library_saves_controller.dart';
import '../../state/server_catalog_controller.dart';
import '../../ui/empty_state.dart';
import '../../ui/error_state.dart';
import '../../ui/strings/app_strings.dart';
import '../catalog/catalog_detail_state.dart';
import '../detail/artist_sections.dart';
import '../downloads/download_row_overlay.dart' show watchDownloadOverlay;
import '../downloads/list_header_refresh.dart';
import '../detail/detail_scaffold.dart';
import '../detail/go_to_radio.dart' show startRadioFrom;
import '../detail/hero_more_menu.dart';
import 'external_page_state_view.dart';
import 'external_artist_about.dart';
import 'external_artist_on_server_section.dart';
import 'external_track_item.dart';

class ExternalArtistScreen extends ConsumerWidget {
  const ExternalArtistScreen({required this.browseId, super.key});

  final String browseId;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final AsyncValue<ExternalPageResult<ExternalArtistPage>> async = ref.watch(
      externalArtistPageProvider(browseId),
    );
    void retry() => ref.invalidate(externalArtistPageProvider(browseId));

    // Un `AsyncError` no debería ocurrir (el repositorio devuelve fallos como
    // valor); si ocurre, es un fallo reintentable como cualquier otro.
    return switch (async) {
      AsyncData(:final ExternalPageResult<ExternalArtistPage> value) =>
        switch (value) {
          ExternalPageSuccess<ExternalArtistPage>(:final page) => _fromPage(
            page,
            retry,
          ),
          ExternalPageFailure<ExternalArtistPage>(:final error) => _fromError(
            error,
            retry,
          ),
        },
      AsyncError() => _unavailable(retry),
      _ => const CatalogDetailLoadingView(),
    };
  }

  Widget _fromPage(ExternalArtistPage page, VoidCallback retry) {
    final ExternalArtistHeader? header = page.artist;
    if (page.externalStatus != ExternalStatus.ok || header == null) {
      final bool isRateLimited =
          page.externalStatus == ExternalStatus.rateLimited;
      return ExternalPageStateView(
        builder: (shell) => ErrorState(
          icon: Icons.cloud_off,
          title: isRateLimited
              ? AppStrings.externalArtistRateLimited
              : AppStrings.externalArtistUnavailable,
          shell: shell,
          onRetry: retry,
        ),
      );
    }
    return _Loaded(header: header, page: page);
  }

  Widget _fromError(ExternalPageError error, VoidCallback retry) {
    return switch (error) {
      // Pedirlo otra vez no va a crear el artista ni arreglar un id mal formado.
      ExternalPageError.notFound ||
      ExternalPageError.invalidBrowseId => ExternalPageStateView(
        builder: (shell) => EmptyState(
          icon: Icons.person_outline,
          title: AppStrings.artistNotFound,
          shell: shell,
        ),
      ),
      ExternalPageError.unavailable ||
      ExternalPageError.network ||
      ExternalPageError.invalidResponse => _unavailable(retry),
    };
  }

  Widget _unavailable(VoidCallback retry) => ExternalPageStateView(
    builder: (shell) => ErrorState(
      icon: Icons.cloud_off,
      title: AppStrings.catalogServerUnavailable,
      shell: shell,
      onRetry: retry,
    ),
  );
}

class _Loaded extends ConsumerStatefulWidget {
  const _Loaded({required this.header, required this.page});

  final ExternalArtistHeader header;
  final ExternalArtistPage page;

  @override
  ConsumerState<_Loaded> createState() => _LoadedState();
}

class _LoadedState extends ConsumerState<_Loaded> {
  late final ListHeaderRefresh _headerRefresh;

  ExternalArtistHeader get header => widget.header;
  ExternalArtistPage get page => widget.page;

  @override
  void initState() {
    super.initState();
    // Sin lotes: sólo cuenta la foto del canal, que relee las filas del
    // catálogo por `video_id` (M19 §3, «Modelo de `departed`», regla c).
    _headerRefresh = ListHeaderRefresh(
      ref: ref,
      source: null,
      items: () => const <TrackListItem>[],
      onRefresh: () => unawaited(
        ref
            .read(externalArtistRowsProvider(header.browseId).notifier)
            .reread(_providerVideoIds()),
      ),
    );
  }

  @override
  void dispose() {
    _headerRefresh.dispose();
    super.dispose();
  }

  List<String> _providerVideoIds() => <String>[
    for (final ExternalPageTrack track in page.topTracks)
      if (track is ExternalPageTrackFromProvider) track.row.videoId,
  ];

  @override
  Widget build(BuildContext context) {
    final bool isFollowed = ref.watch(
      librarySavesControllerProvider.select(
        (LibrarySavesState saves) => saves.isFollowingExternal(
          header.browseId,
          rowSaysFollowed: page.isFollowed,
        ),
      ),
    );
    // Filas que la relectura ya encontró en el catálogo: sustituyen a la del
    // proveedor en su sitio.
    final Map<String, TrackListItemResponse> found = ref.watch(
      externalArtistRowsProvider(header.browseId),
    );
    final List<TrackListItem> items = watchDownloadOverlay(ref, <TrackListItem>[
      for (final ExternalPageTrack track in page.topTracks)
        switch (track) {
          ExternalPageTrackOnServer(:final row) => trackListItemFromResponse(
            row,
          ),
          ExternalPageTrackFromProvider(:final row) => _providerRowItem(
            row,
            found,
          ),
        },
    ]);
    final Set<String> externalIds = <String>{
      for (final ExternalPageTrack track in page.topTracks)
        if (track is ExternalPageTrackFromProvider) track.row.videoId,
    };
    final TrackList list = TrackList(
      id: header.browseId,
      kind: TrackListKind.artist,
      title: header.name,
      items: items,
      // El estado de descarga de las filas del proveedor lo lleva
      // `externalDownloadControllerProvider`, no este resumen.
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
      // D-52: el texto del proveedor tal cual; sin él, la línea queda vacía.
      meta: header.monthlyListeners ?? '',
      coverArtworkId: header.artwork?.artworkId,
      circleCover: true,
      showPlaybackButtons: false,
      inertTrackIds: externalIds,
      extraButtons: <Widget>[
        if (page.canFollowArtist)
          HeroSquareButton(
            icon: isFollowed
                ? Icons.how_to_reg_rounded
                : Icons.person_add_alt_1_outlined,
            // Dice el estado, no la acción (como el artista del catálogo).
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
                    ? saves.unfollowExternalArtist(header.browseId)
                    : saves.followExternalArtist(header.browseId),
              );
            },
          ),
        if (header.catalogArtistId case final String catalogArtistId)
          HeroMoreButton(
            menuTitle: header.name,
            actions: <HeroMenuAction>[
              HeroMenuAction(
                label: AppStrings.actionGoToRadio,
                onSelected: () => unawaited(
                  startRadioFrom(
                    context,
                    ref,
                    entryKind: RadioEntryKind.artist,
                    entryId: catalogArtistId,
                  ),
                ),
              ),
            ],
          ),
      ],
      leadingSections: <Widget>[
        if (header.description case final String description)
          ExternalArtistAbout(description: description),
        if (page.onYourServer case final ExternalArtistOnServer onServer
            when !onServer.isEmpty)
          ExternalArtistOnServerSection(
            onYourServer: onServer,
            artistId: header.browseId,
            artistName: header.name,
          ),
      ],
      extraSections: <Widget>[
        DiscographySection(
          albums: <Album>[
            for (final ExternalAlbumRow row in page.albums)
              _albumOf(row, AlbumKind.album),
            for (final ExternalAlbumRow row in page.singles)
              _albumOf(row, AlbumKind.single),
          ],
          routeFor: Routes.albumPageFromBrowseId,
        ),
        SimilarArtistsSection(
          artists: <Artist>[
            for (final ExternalArtistRow row in page.related) _artistOf(row),
          ],
          routeFor: Routes.externalArtist,
        ),
      ],
    );
  }

  Album _albumOf(ExternalAlbumRow row, AlbumKind kind) => Album(
    id: row.browseId,
    title: row.title,
    artistId: header.browseId,
    artistName: header.name,
    year: row.year,
    artworkId: row.artwork?.artworkId,
    trackIds: const <String>[],
    kind: kind,
  );

  Artist _artistOf(ExternalArtistRow row) => Artist(
    id: row.browseId,
    name: row.name,
    artworkId: row.artwork?.artworkId,
    albumIds: const <String>[],
    topTrackIds: const <String>[],
    similarArtistIds: const <String>[],
  );
}

TrackListItem _providerRowItem(
  ExternalTrackRow row,
  Map<String, TrackListItemResponse> found,
) {
  final TrackListItemResponse? foundRow = found[row.videoId];
  return foundRow == null
      ? externalTrackListItem(row)
      : trackListItemFromResponse(foundRow);
}
