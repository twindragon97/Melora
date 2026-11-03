/// Las carátulas que lleva cada respuesta del servidor (m27-artwork §3.1,
/// R-H3). Quien consume la respuesta las funde en el `ArtworkStore`; el
/// dominio solo conserva el `artworkId`.
library;

import '../../domain/recent_context.dart';
import '../../domain/server_artwork.dart';
import 'album_page.dart';
import 'catalog_responses.dart';
import 'downloads_responses.dart';
import 'history_repository.dart';
import 'library_saves_repository.dart';
import 'mixes_repository.dart';
import 'playlists_repository.dart';
import 'search_responses.dart';
import 'spotify_imports_repository.dart';

List<ServerArtwork> _present(Iterable<ServerArtwork?> candidates) =>
    <ServerArtwork>[
      for (final ServerArtwork? candidate in candidates) ?candidate,
    ];

List<ServerArtwork> artworksOfTrackRow(TrackListItemResponse row) =>
    _present(<ServerArtwork?>[row.track.artwork, row.track.album?.artwork]);

List<ServerArtwork> _artworksOfTrackRows(
  Iterable<TrackListItemResponse> rows,
) => <ServerArtwork>[for (final row in rows) ...artworksOfTrackRow(row)];

List<ServerArtwork> artworksOfArtistDetail(ArtistDetailResponse response) =>
    _present(<ServerArtwork?>[
      response.artwork,
      ...response.albums.map((AlbumSummaryResponse a) => a.artwork),
    ]);

List<ServerArtwork> artworksOfExternalTrackRows(
  Iterable<ExternalTrackRow> rows,
) => _present(rows.map((ExternalTrackRow r) => r.artwork));

List<ServerArtwork> _artworksOfPageTracks(List<ExternalPageTrack> tracks) =>
    <ServerArtwork>[
      for (final ExternalPageTrack track in tracks)
        ...switch (track) {
          ExternalPageTrackOnServer(:final row) => artworksOfTrackRow(row),
          ExternalPageTrackFromProvider(:final row) => _present(
            <ServerArtwork?>[row.artwork],
          ),
        },
    ];

List<ServerArtwork> artworksOfSearch(SearchResponse response) {
  final Object? top = response.topResult?.item;
  return <ServerArtwork>[
    ..._artworksOfTrackRows(response.tracks.onYourServer),
    ...artworksOfExternalTrackRows(response.tracks.notOnYourServerYet),
    ..._present(
      response.artists.notOnYourServerYet.map(
        (ExternalArtistRow r) => r.artwork,
      ),
    ),
    ..._present(
      response.albums.onYourServer.map((AlbumSummaryResponse r) => r.artwork),
    ),
    ..._present(
      response.albums.notOnYourServerYet.map((ExternalAlbumRow r) => r.artwork),
    ),
    ...switch (top) {
      final TrackListItemResponse row => artworksOfTrackRow(row),
      final ExternalTrackRow row => _present(<ServerArtwork?>[row.artwork]),
      final ExternalArtistRow row => _present(<ServerArtwork?>[row.artwork]),
      final AlbumSummaryResponse row => _present(<ServerArtwork?>[row.artwork]),
      final ExternalAlbumRow row => _present(<ServerArtwork?>[row.artwork]),
      _ => const <ServerArtwork>[],
    },
  ];
}

List<ServerArtwork> artworksOfExternalArtistPage(ExternalArtistPage page) =>
    <ServerArtwork>[
      ..._present(<ServerArtwork?>[page.artist?.artwork]),
      ..._artworksOfPageTracks(page.topTracks),
      ..._present(page.albums.map((ExternalAlbumRow r) => r.artwork)),
      ..._present(page.singles.map((ExternalAlbumRow r) => r.artwork)),
      ..._present(page.related.map((ExternalArtistRow r) => r.artwork)),
      ..._artworksOfTrackRows(page.onYourServer?.tracks ?? const []),
      ..._present(
        (page.onYourServer?.albums ?? const <AlbumSummaryResponse>[]).map(
          (AlbumSummaryResponse a) => a.artwork,
        ),
      ),
    ];

List<ServerArtwork> artworksOfExternalGenrePage(ExternalGenrePage page) =>
    _artworksOfPageTracks(page.tracks);

List<ServerArtwork> artworksOfPlaylistSummaries(
  Iterable<PlaylistSummary> summaries,
) => <ServerArtwork>[
  for (final PlaylistSummary summary in summaries) ...summary.artworkTiles,
];

List<ServerArtwork> artworksOfPlaylistDetail(
  PlaylistDetail detail,
) => <ServerArtwork>[
  ...artworksOfPlaylistSummaries(<PlaylistSummary>[detail.summary]),
  ..._artworksOfTrackRows(detail.items.map((PlaylistEntry entry) => entry.row)),
];

List<ServerArtwork> artworksOfLikedTracks(Iterable<LikedTrackEntry> entries) =>
    _artworksOfTrackRows(entries.map((LikedTrackEntry entry) => entry.row));

List<ServerArtwork> artworksOfSavedAlbums(Iterable<SavedAlbumEntry> entries) =>
    _present(entries.map((SavedAlbumEntry entry) => entry.album.artwork));

List<ServerArtwork> artworksOfFollowedArtists(
  Iterable<FollowedArtistEntry> entries,
) => _present(entries.map((FollowedArtistEntry e) => e.artist.artwork));

List<ServerArtwork> artworksOfFollowedExternalArtists(
  Iterable<ExternalFollowedArtistEntry> entries,
) => _present(entries.map((ExternalFollowedArtistEntry e) => e.artist.artwork));

List<ServerArtwork> artworksOfHistoryItems(
  Iterable<HistoryItemResponse> items,
) => _artworksOfTrackRows(items.map((HistoryItemResponse i) => i.row));

List<ServerArtwork> artworksOfRecentContexts(Iterable<RecentContext> items) =>
    _present(
      items.expand(
        (RecentContext c) => <ServerArtwork?>[c.artwork, ...c.artworkTiles],
      ),
    );

List<ServerArtwork> artworksOfDownloadRows(Iterable<DownloadListRow> rows) =>
    _present(rows.map((DownloadListRow r) => r.displaySnapshot?.artwork));

List<ServerArtwork> artworksOfAlbumPage(AlbumPage page) => <ServerArtwork>[
  ..._present(<ServerArtwork?>[page.album?.artwork]),
  ..._artworksOfPageTracks(page.items),
];

List<ServerArtwork> artworksOfSpotifyAlbumCandidates(
  Iterable<SpotifyAlbumCandidate> candidates,
) => _present(candidates.map((SpotifyAlbumCandidate c) => c.artwork));

List<ServerArtwork> artworksOfMixSummaries(Iterable<MixSummary> summaries) =>
    <ServerArtwork>[
      for (final MixSummary summary in summaries) ...summary.artwork,
    ];

List<ServerArtwork> artworksOfMixDetail(MixDetail detail) => <ServerArtwork>[
  ...artworksOfMixSummaries(<MixSummary>[detail.summary]),
  ..._artworksOfTrackRows(detail.items),
];

List<ServerArtwork> artworksOfHomeRecommendations(
  HomeRecommendations recommendations,
) => <ServerArtwork>[
  ..._artworksOfTrackRows(recommendations.quickPicks),
  ..._present(
    (recommendations.becauseYouPlayed?.albums ?? const <AlbumSummaryResponse>[])
        .map((AlbumSummaryResponse a) => a.artwork),
  ),
];
