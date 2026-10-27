// B2 (D-258): una fila retirada del proveedor y sin audio no es "algo que
// descargar" ni "falta": no cuenta en el total ni activa "Download all".

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/features/detail/detail_scaffold.dart';

TrackListItem _item(
  String id,
  Availability availability, {
  bool retired = false,
}) {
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
    availability: availability,
    playbackState: PlaybackState.idle,
    duration: track.duration,
    availableActions: const <TrackAction>[],
    isUpstreamUnavailable: retired,
  );
}

TrackList _list(List<TrackListItem> items) => TrackList(
  id: 'album-1',
  kind: TrackListKind.album,
  title: 'Album',
  subtitle: null,
  artworkId: null,
  items: items,
  summary: TrackListDownloadSummary.from(items),
);

List<TrackListItem> _nineAvailable() => <TrackListItem>[
  for (int i = 0; i < 9; i++) _item('a$i', Availability.available),
];

void main() {
  test('9 disponibles y 1 retirada sin audio: nada que descargar ni faltar', () {
    final TrackList list = _list(<TrackListItem>[
      ..._nineAvailable(),
      _item('gone', Availability.notAvailable, retired: true),
    ]);

    expect(hasSomethingToDownload(list), isFalse);
    expect(list.summary.total, 9);
    expect(list.summary.available, list.summary.total);
    expect(list.items, hasLength(10), reason: 'la fila sigue visible');
  });

  test('8 disponibles, 1 retirada y 1 normal no disponible: falta 1', () {
    final TrackList list = _list(<TrackListItem>[
      for (int i = 0; i < 8; i++) _item('a$i', Availability.available),
      _item('gone', Availability.notAvailable, retired: true),
      _item('missing', Availability.notAvailable),
    ]);

    expect(hasSomethingToDownload(list), isTrue);
    expect(list.summary.total, 9);
    expect(list.summary.available, 8);
    expect(list.summary.total - list.summary.available, 1);
  });

  test('una marcada con audio cuenta como disponible', () {
    final TrackList list = _list(<TrackListItem>[
      ..._nineAvailable(),
      _item('kept', Availability.available, retired: true),
    ]);

    expect(hasSomethingToDownload(list), isFalse);
    expect(list.summary.total, 10);
    expect(list.summary.available, 10);
  });
}
