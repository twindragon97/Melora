/// Sección «On your server» de la página externa de un artista (M10 v2 B.5):
/// lo que el catálogo ya tiene de él, como filas de pista normales y tarjetas
/// de álbum del catálogo. Sin «See all» (desviación de la versión).
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/layout_resolver.dart';
import '../../app/routing/routes.dart';
import '../../app/theme/melora_shell.dart';
import '../../data/api/search_responses.dart';
import '../../domain/album.dart';
import '../../domain/artwork.dart';
import '../../domain/track_list.dart';
import '../../state/playback_controller.dart';
import '../../state/server_catalog_controller.dart';
import '../../ui/album_card.dart';
import '../../ui/section_header.dart';
import '../../ui/strings/app_strings.dart';
import '../../ui/track_row.dart';
import '../../ui/track_table_row.dart';
import '../common/desktop_page.dart';
import '../common/desktop_tiles.dart';
import '../common/page_layout.dart';
import '../detail/desktop_track_menu.dart';
import '../detail/detail_scaffold.dart';

class ExternalArtistOnServerSection extends ConsumerWidget {
  const ExternalArtistOnServerSection({
    required this.onYourServer,
    required this.artistId,
    required this.artistName,
    this.showAlbums = true,
    super.key,
  });

  /// La página de reserva del catálogo ya pinta la discografía completa del
  /// artista: ahí sólo se enseñan las pistas, para no repetir álbumes.
  final bool showAlbums;

  final ExternalArtistOnServer onYourServer;
  final String artistId;
  final String artistName;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    if (onYourServer.tracks.isEmpty &&
        (!showAlbums || onYourServer.albums.isEmpty)) {
      return const SizedBox.shrink();
    }
    final bool isDesktop =
        ref.watch(meloraShellProvider) == MeloraShell.desktop;
    final PlaybackSessionState playback = ref.watch(playbackControllerProvider);
    final List<TrackListItem> items = <TrackListItem>[
      for (final row in onYourServer.tracks) trackListItemFromResponse(row),
    ];
    final List<Album> albums = <Album>[
      if (showAlbums)
        for (final row in onYourServer.albums)
          albumFromSummary(row, artistId: artistId, artistName: artistName),
    ];

    if (isDesktop) {
      return Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: <Widget>[
          const DesktopSectionTitle(title: AppStrings.searchOnYourServer),
          const SizedBox(height: 14),
          for (final (int i, TrackListItem item) in items.indexed)
            Padding(
              padding: const EdgeInsets.only(bottom: 2),
              child: TrackTableRow(
                index: i + 1,
                item: item,
                isNowPlaying: item.track.id == playback.currentTrackId,
                isPlaying: playback.isPlayingTrackId(item.track.id),
                showDisabledDownloadScaffold: true,
                onTap: () =>
                    handleTrackAction(context, ref, item, TrackAction.play),
                onAction: (TrackAction action) =>
                    handleTrackAction(context, ref, item, action),
                onContextMenu: (Offset position) =>
                    showDesktopTrackMenu(context, ref, item, position),
              ),
            ),
          if (albums.isNotEmpty) ...<Widget>[
            const SizedBox(height: 18),
            DesktopGrid(
              minTileWidth: 160,
              gap: 16,
              children: <Widget>[
                for (final Album album in albums)
                  DesktopAlbumTile(
                    album: album,
                    subtitle: albumYearLabel(album),
                    onTap: () => context.go(Routes.catalogAlbum(album.id)),
                  ),
              ],
            ),
          ],
        ],
      );
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        const Padding(
          padding: EdgeInsets.symmetric(horizontal: pageSideGap),
          child: SectionHeader(title: AppStrings.searchOnYourServer),
        ),
        const SizedBox(height: 13),
        Padding(
          padding: const EdgeInsets.symmetric(horizontal: pageSideGap),
          child: Column(
            children: <Widget>[
              for (final TrackListItem item in items)
                Padding(
                  padding: const EdgeInsets.only(bottom: 2),
                  child: TrackRow(
                    item: item,
                    isNowPlaying: item.track.id == playback.currentTrackId,
                    isPlaying: playback.isPlayingTrackId(item.track.id),
                    showDisabledDownloadScaffold: true,
                    onTap: () =>
                        handleTrackAction(context, ref, item, TrackAction.play),
                    onAction: (TrackAction action) =>
                        handleTrackAction(context, ref, item, action),
                    onLongPress: () => showTrackActionSheet(context, ref, item),
                  ),
                ),
            ],
          ),
        ),
        if (albums.isNotEmpty) ...<Widget>[
          const SizedBox(height: 16),
          Rail(
            children: <Widget>[
              for (final Album album in albums)
                AlbumCard(
                  title: album.title,
                  subtitle: albumYearLabel(album),
                  artwork: Artwork(id: album.artworkId),
                  size: 126,
                  initialsFontSize: 27,
                  compactText: true,
                  onTap: () => context.push(Routes.catalogAlbum(album.id)),
                ),
            ],
          ),
        ],
      ],
    );
  }
}
