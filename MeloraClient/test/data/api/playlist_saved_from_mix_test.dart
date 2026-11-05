/// M23c C1: `saved_from_mix` es una clave aparte de `origin` (§5.3).
library;

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/playlists_repository.dart';

Map<String, dynamic> _json(Map<String, dynamic> extra) => <String, dynamic>{
  'id': 'p1',
  'name': 'Power Metal Mix',
  'description': null,
  'track_count': 25,
  'created_at': '2026-10-01T10:00:00Z',
  'updated_at': '2026-10-02T10:00:00Z',
  'revision': 1,
  ...extra,
};

void main() {
  test('copia de mix: saved_from_mix y sin origin', () {
    final PlaylistSummary summary = PlaylistSummary.fromJson(
      _json(<String, dynamic>{
        'origin': null,
        'saved_from_mix': <String, dynamic>{
          'kind': 'genre',
          'title': 'Power Metal Mix',
        },
      }),
    );

    expect(summary.savedFromMix!.kind, 'genre');
    expect(summary.savedFromMix!.title, 'Power Metal Mix');
    expect(summary.origin, isNull);
  });

  test('playlist sin saved_from_mix (null o ausente)', () {
    expect(
      PlaylistSummary.fromJson(
        _json(<String, dynamic>{'saved_from_mix': null}),
      ).savedFromMix,
      isNull,
    );
    expect(
      PlaylistSummary.fromJson(_json(<String, dynamic>{})).savedFromMix,
      isNull,
    );
  });

  test('saved_from_mix malformado no tira el resumen', () {
    final PlaylistSummary summary = PlaylistSummary.fromJson(
      _json(<String, dynamic>{
        'saved_from_mix': <String, dynamic>{'kind': 'genre'},
      }),
    );

    expect(summary.savedFromMix, isNull);
    expect(summary.name, 'Power Metal Mix');
  });

  test('copyWith conserva saved_from_mix', () {
    final PlaylistSummary summary = PlaylistSummary.fromJson(
      _json(<String, dynamic>{
        'saved_from_mix': <String, dynamic>{'kind': 'artist', 'title': 'X Mix'},
      }),
    ).copyWith(trackCount: 3);

    expect(summary.savedFromMix!.title, 'X Mix');
  });
}
