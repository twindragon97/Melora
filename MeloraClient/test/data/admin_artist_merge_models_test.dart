// M24d-2 C7-1a: modelos de artista sobre el JSON literal que emite el servidor.
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/admin_duplicates_repository.dart';
import 'package:melora_client/domain/server_artwork.dart';

Map<String, dynamic> _artwork() => <String, dynamic>{
  'artwork_id': 'art-1',
  'state': 'available',
  'blurhash': 'LEHV6nWB2yk8pyo0adR*.7kCMdnj',
  'url': '/api/v1/artwork/art-1/{profile}',
};

Map<String, dynamic> _pairJson() => <String, dynamic>{
  'pair_key': 'aaa:bbb',
  'a': <String, dynamic>{
    'id': 'aaaa0000-0000-0000-0000-000000000001',
    'name': "Guns N' Roses",
    'artwork': _artwork(),
    'track_count': 3,
  },
  'b': <String, dynamic>{
    'id': 'bbbb0000-0000-0000-0000-000000000002',
    'name': "Guns N' Roses",
    'artwork': null,
    'track_count': 1,
  },
  'signals': <Map<String, dynamic>>[
    <String, dynamic>{'kind': 'same_name'},
    <String, dynamic>{'kind': 'same_mbid'},
  ],
};

Map<String, dynamic> _detailJson({
  String? channel = 'UCzP0b7Zk-Nv11',
  String? mbid = '5b11f4ce-a62d-471e-81fc-a69a8278c7da',
}) => <String, dynamic>{
  'id': 'aaaa0000-0000-0000-0000-000000000001',
  'name': 'Nirvana',
  'artwork': null,
  'youtube_channel_id': channel,
  'mbid': mbid,
  'track_count': 6,
  'album_count': 1,
  'created_at': '2026-03-12T10:00:00+00:00',
};

Map<String, dynamic> _artistPreviewJson() => <String, dynamic>{
  'absorbed': _detailJson(),
  'survivor': _detailJson(),
  'audio_outcome': 'none',
  'cancels_download': false,
  'warnings': <String>[],
  // El servidor manda la RAZÓN o nada: `"mbid_conflict"` o `null`, nunca un
  // booleano (`merge_preview.py`: `blocked: str | None`).
  'blocked': 'mbid_conflict',
  'suggested_survivor_id': 'bbbb0000-0000-0000-0000-000000000002',
};

Map<String, dynamic> _trackDetailJson() => <String, dynamic>{
  'id': 't1',
  'title': 'Song',
  'artist_name': 'Artist',
  'featured': <String>[],
  'artwork': null,
  'duration_ms': 1000,
  'version_type': '',
  'version_label': '',
  'explicitness': 'unknown',
  'albums': <Map<String, dynamic>>[],
  'video_id': null,
  'audio_state': 'none',
  'created_at': '2026-03-12T10:00:00+00:00',
};

Map<String, dynamic> _trackPreviewJson(Map<String, dynamic> extra) =>
    <String, dynamic>{
      'absorbed': _trackDetailJson(),
      'survivor': _trackDetailJson(),
      'audio_outcome': 'none',
      'cancels_download': false,
      'warnings': <String>[],
      'suggested_survivor_id': 't1',
      ...extra,
    };

void main() {
  group('DuplicateArtistPair', () {
    test('parsea el par completo y un lado sin artwork', () {
      final pair = DuplicateArtistPair.fromJson(_pairJson());
      expect(pair.pairKey, 'aaa:bbb');
      expect(pair.a.name, "Guns N' Roses");
      expect(pair.a.artwork?.artworkId, 'art-1');
      expect(pair.a.artwork?.state, ServerArtworkState.available);
      expect(pair.b.artwork, isNull);
      expect(pair.a.trackCount, 3);
      expect(pair.b.trackCount, 1);
      expect(pair.signals.map((s) => s.kind), <String>[
        'same_name',
        'same_mbid',
      ]);
    });

    test('lanza si a un lado le falta track_count', () {
      final json = _pairJson();
      (json['b'] as Map<String, dynamic>).remove('track_count');
      expect(
        () => DuplicateArtistPair.fromJson(json),
        throwsA(isA<TypeError>()),
      );
    });

    test('lanza si a un lado le falta name', () {
      final json = _pairJson();
      (json['a'] as Map<String, dynamic>).remove('name');
      expect(
        () => DuplicateArtistPair.fromJson(json),
        throwsA(isA<TypeError>()),
      );
    });
  });

  group('ArtistMergePreview', () {
    test('parsea la vista previa con blocked true', () {
      final preview = ArtistMergePreview.fromJson(_artistPreviewJson());
      expect(preview.blocked, isTrue);
      expect(preview.audioOutcome, MergeAudioOutcome.none);
      expect(preview.cancelsDownload, isFalse);
      expect(preview.warnings, isEmpty);
      expect(preview.absorbed.trackCount, 6);
      expect(preview.survivor.albumCount, 1);
      expect(preview.absorbed.mbid, '5b11f4ce-a62d-471e-81fc-a69a8278c7da');
      expect(preview.absorbed.youtubeChannelId, 'UCzP0b7Zk-Nv11');
      expect(
        preview.absorbed.createdAt,
        DateTime.parse('2026-03-12T10:00:00+00:00'),
      );
      expect(
        preview.suggestedSurvivorId,
        'bbbb0000-0000-0000-0000-000000000002',
      );
    });

    test('blocked nulo o ausente dan false', () {
      final json = _artistPreviewJson()..['blocked'] = null;
      expect(ArtistMergePreview.fromJson(json).blocked, isFalse);
      json.remove('blocked');
      expect(ArtistMergePreview.fromJson(json).blocked, isFalse);
    });
  });

  group('MergeArtistDetail', () {
    test('youtube_channel_id y mbid nulos', () {
      final detail = MergeArtistDetail.fromJson(
        _detailJson(channel: null, mbid: null),
      );
      expect(detail.youtubeChannelId, isNull);
      expect(detail.mbid, isNull);
      expect(detail.artwork, isNull);
    });

    test('lanza si falta name', () {
      final json = _detailJson()..remove('name');
      expect(() => MergeArtistDetail.fromJson(json), throwsA(isA<TypeError>()));
    });
  });

  group('MergePreview (pistas) y blocked', () {
    // En pistas el servidor manda siempre `null` ahí, pero el parseo es el
    // mismo para los dos caminos, así que se comprueba con la forma real.
    test('null o ausente dan false; una razón se respeta', () {
      expect(
        MergePreview.fromJson(_trackPreviewJson({'blocked': null})).blocked,
        isFalse,
      );
      expect(MergePreview.fromJson(_trackPreviewJson({})).blocked, isFalse);
      expect(
        MergePreview.fromJson(
          _trackPreviewJson({'blocked': 'mbid_conflict'}),
        ).blocked,
        isTrue,
      );
    });
  });
}
