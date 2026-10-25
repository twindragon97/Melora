// Pruebas de `TrackListDownloadSummary.from` (bloque B1): una lista que
// mezcla los siete estados de disponibilidad a la vez.

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/domain/artwork.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/domain/track_list.dart';

TrackListItem _itemWith(Availability availability, String id) {
  final Track track = Track(
    id: id,
    title: 'Track $id',
    artistId: 'artist-1',
    artistName: 'AC/DC',
    albumId: 'album-1',
    albumName: 'Back in Black',
    duration: const Duration(minutes: 3),
    artworkId: 'artwork-$id',
    trackNumber: 1,
    isExplicit: false,
    variantKey: 'variant-$id',
  );
  return TrackListItem(
    track: track,
    artwork: Artwork(id: 'artwork-$id'),
    availability: availability,
    playbackState: PlaybackState.idle,
    duration: track.duration,
    availableActions: const <TrackAction>[],
  );
}

void main() {
  test(
    'TrackListDownloadSummary.from cuenta correctamente los siete estados mezclados',
    () {
      final List<TrackListItem> items = <TrackListItem>[
        _itemWith(Availability.notAvailable, 'not-available'),
        _itemWith(Availability.matching, 'matching'),
        _itemWith(Availability.needsPick, 'needs-pick'),
        _itemWith(Availability.queued, 'queued'),
        _itemWith(Availability.downloading, 'downloading'),
        _itemWith(Availability.available, 'available'),
        _itemWith(Availability.failed, 'failed'),
      ];

      final TrackListDownloadSummary summary = TrackListDownloadSummary.from(
        items,
      );

      expect(summary.total, 7);
      expect(summary.available, 1);
      expect(summary.downloading, 1);
      expect(summary.queued, 1);
      expect(summary.needsPick, 1);
      expect(summary.failed, 1);
      // No hay un estado "cancelled" en Availability: la derivación desde
      // una lista de TrackListItem siempre da 0 (ver comentario de la
      // clase en domain/track_list.dart).
      expect(summary.cancelled, 0);
    },
  );

  test('TrackListDownloadSummary.from cuenta las filas en Matching aparte', () {
    final TrackListDownloadSummary summary =
        TrackListDownloadSummary.from(<TrackListItem>[
          _itemWith(Availability.matching, 'm1'),
          _itemWith(Availability.matching, 'm2'),
          _itemWith(Availability.notAvailable, 'n1'),
        ]);

    expect(summary.total, 3);
    expect(summary.matching, 2);
    expect(summary.available, 0);
    expect(summary.failed, 0);
  });

  test('TrackListDownloadSummary.from con lista vacía da todo a cero', () {
    final TrackListDownloadSummary summary = TrackListDownloadSummary.from(
      const <TrackListItem>[],
    );

    expect(summary.total, 0);
    expect(summary.available, 0);
    expect(summary.downloading, 0);
    expect(summary.queued, 0);
    expect(summary.needsPick, 0);
    expect(summary.failed, 0);
    expect(summary.cancelled, 0);
  });
}
