// M24d-2 C7-1b: el tipo (`track`/`artist`) viaja en la forma que exige cada ruta
// y las llamadas de pistas piden exactamente lo de antes (URL literal).
library;

import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/admin_duplicates_repository.dart';

class _Adapter implements HttpClientAdapter {
  _Adapter(this.status, this.body);

  final int status;
  final Object? body;
  final List<RequestOptions> calls = <RequestOptions>[];

  @override
  void close({bool force = false}) {}

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    calls.add(options);
    return ResponseBody.fromString(
      jsonEncode(body),
      status,
      headers: <String, List<String>>{
        Headers.contentTypeHeader: <String>['application/json'],
      },
    );
  }
}

const String _base = 'http://melora.test/';
const String _api = 'http://melora.test/api/v1/admin/catalog';

(AdminDuplicatesRepository, _Adapter) _repo(int status, Object? body) {
  final _Adapter adapter = _Adapter(status, body);
  return (
    AdminDuplicatesRepository(Dio()..httpClientAdapter = adapter),
    adapter,
  );
}

Map<String, dynamic> _artistSide(String id) => <String, dynamic>{
  'id': id,
  'name': 'Artist $id',
  'artwork': null,
  'track_count': 2,
};

Map<String, dynamic> _artistDetail(String id, {String? mbid}) =>
    <String, dynamic>{
      'id': id,
      'name': 'Artist $id',
      'artwork': null,
      'youtube_channel_id': null,
      'mbid': mbid,
      'track_count': 3,
      'album_count': 1,
      'created_at': '2026-11-01T10:00:00+00:00',
    };

Map<String, dynamic> _trackDetail(String id) => <String, dynamic>{
  'id': id,
  'title': 'T$id',
  'artist_name': 'X',
  'featured': <String>[],
  'artwork': null,
  'duration_ms': 1000,
  'version_type': 'original',
  'version_label': '',
  'explicitness': 'unknown',
  'albums': <Object>[],
  'video_id': null,
  'audio_state': 'none',
  'created_at': '2026-11-01T10:00:00+00:00',
};

Map<String, dynamic> _previewBody(Map<String, dynamic> Function(String) side) =>
    <String, dynamic>{
      'absorbed': side('a'),
      'survivor': side('b'),
      'audio_outcome': 'none',
      'cancels_download': false,
      'warnings': <String>[],
      'blocked': null,
      'suggested_survivor_id': 'b',
    };

Map<String, dynamic> _problem(String code) => <String, dynamic>{
  'type': 'about:blank',
  'title': 'Conflicto',
  'status': 409,
  'code': code,
};

void main() {
  group('lista de pares', () {
    test(
      'artistas: pide kind=artist y devuelve la página de artistas',
      () async {
        final (AdminDuplicatesRepository repo, _Adapter adapter) = _repo(
          200,
          <String, dynamic>{
            'items': <Map<String, dynamic>>[
              <String, dynamic>{
                'pair_key': 'a:b',
                'a': _artistSide('a'),
                'b': _artistSide('b'),
                'signals': <Object>[],
              },
            ],
            'next_cursor': 'a:b',
            'total': 4,
          },
        );

        final DuplicatesPageResult result = await repo.fetchArtistPairs(
          baseUrl: _base,
          limit: 10,
        );

        expect(
          adapter.calls.single.uri.toString(),
          '$_api/duplicates?kind=artist&limit=10',
        );
        expect(result, isA<DuplicatesArtistPageLoaded>());
        final DuplicatesArtistPageLoaded page =
            result as DuplicatesArtistPageLoaded;
        expect(page.total, 4);
        expect(page.nextCursor, 'a:b');
        expect(page.pairs.single.a.name, 'Artist a');
      },
    );

    test('pistas: sigue pidiendo kind=track con limit y cursor', () async {
      final (AdminDuplicatesRepository repo, _Adapter adapter) = _repo(
        200,
        <String, dynamic>{'items': <Object>[], 'next_cursor': null, 'total': 0},
      );

      final DuplicatesPageResult result = await repo.fetchTrackPairs(
        baseUrl: _base,
        cursor: '1:2',
        limit: 7,
      );

      expect(
        adapter.calls.single.uri.toString(),
        '$_api/duplicates?kind=track&limit=7&cursor=1%3A2',
      );
      expect(result, isA<DuplicatesPageLoaded>());
    });

    test('403 es Forbidden también en artistas', () async {
      final (AdminDuplicatesRepository repo, _) = _repo(
        403,
        <String, dynamic>{},
      );
      expect(
        await repo.fetchArtistPairs(baseUrl: _base),
        isA<DuplicatesPageForbidden>(),
      );
    });
  });

  group('descartes: el tipo va en el cuerpo', () {
    test('artistas', () async {
      final (AdminDuplicatesRepository repo, _Adapter adapter) = _repo(
        204,
        null,
      );
      expect(
        await repo.dismissArtists(baseUrl: _base, aId: 'a', bId: 'b'),
        DuplicateChangeResult.done,
      );
      expect(
        await repo.undismissArtists(baseUrl: _base, aId: 'a', bId: 'b'),
        DuplicateChangeResult.done,
      );
      expect(adapter.calls[0].uri.toString(), '$_api/duplicates/dismiss');
      expect(adapter.calls[0].data, <String, String>{
        'kind': 'artist',
        'a_id': 'a',
        'b_id': 'b',
      });
      expect(adapter.calls[1].uri.toString(), '$_api/duplicates/undismiss');
      expect((adapter.calls[1].data as Map)['kind'], 'artist');
    });

    test('pistas: igual que antes', () async {
      final (AdminDuplicatesRepository repo, _Adapter adapter) = _repo(
        204,
        null,
      );
      await repo.dismiss(baseUrl: _base, aId: 'a', bId: 'b');
      await repo.undismiss(baseUrl: _base, aId: 'a', bId: 'b');
      expect(adapter.calls[0].uri.toString(), '$_api/duplicates/dismiss');
      expect(adapter.calls[0].data, <String, String>{
        'kind': 'track',
        'a_id': 'a',
        'b_id': 'b',
      });
      expect(adapter.calls[1].uri.toString(), '$_api/duplicates/undismiss');
      expect((adapter.calls[1].data as Map)['kind'], 'track');
    });
  });

  group('vista previa: el tipo va en la ruta', () {
    test('artistas: /artist/ y devuelve ArtistMergePreview', () async {
      final (AdminDuplicatesRepository repo, _Adapter adapter) = _repo(
        200,
        _previewBody((String id) => _artistDetail(id, mbid: 'm')),
      );
      final ArtistMergePreviewResult result = await repo
          .fetchArtistMergePreview(
            baseUrl: _base,
            absorbedId: 'a',
            survivorId: 'b',
          );
      expect(
        adapter.calls.single.uri.toString(),
        '$_api/artist/a/merge-preview?into=b',
      );
      expect(result, isA<ArtistMergePreviewLoaded>());
      expect((result as ArtistMergePreviewLoaded).preview.survivor.mbid, 'm');
    });

    test('pistas: /track/ y devuelve MergePreview', () async {
      final (
        AdminDuplicatesRepository repo,
        _Adapter adapter,
      ) = _repo(200, <String, dynamic>{
        ..._previewBody(_trackDetail),
        'audio_outcome': 'none',
        'warnings': <String>[],
      });
      final MergePreviewResult result = await repo.fetchTrackMergePreview(
        baseUrl: _base,
        absorbedId: 'a',
        survivorId: 'b',
      );
      expect(
        adapter.calls.single.uri.toString(),
        '$_api/track/a/merge-preview?into=b',
      );
      expect(result, isA<MergePreviewLoaded>());
    });

    test('404 es Gone en artistas', () async {
      final (AdminDuplicatesRepository repo, _) = _repo(
        404,
        <String, dynamic>{},
      );
      expect(
        await repo.fetchArtistMergePreview(
          baseUrl: _base,
          absorbedId: 'a',
          survivorId: 'b',
        ),
        isA<ArtistMergePreviewGone>(),
      );
    });
  });

  group('fusionar: el tipo va en la ruta', () {
    const Map<String, dynamic> ok = <String, dynamic>{
      'merge_id': 'm1',
      'survivor_id': 'b',
      'audio_outcome': 'none',
      'download_cancelled': false,
    };

    test('artistas: /artist/', () async {
      final (AdminDuplicatesRepository repo, _Adapter adapter) = _repo(200, ok);
      final MergeResult result = await repo.mergeArtists(
        baseUrl: _base,
        absorbedId: 'a',
        survivorId: 'b',
      );
      expect(adapter.calls.single.uri.toString(), '$_api/artist/a/merge');
      expect(adapter.calls.single.data, <String, Object?>{
        'into_id': 'b',
        'reason': null,
      });
      expect(result, isA<MergeDone>());
    });

    test('pistas: /track/', () async {
      final (AdminDuplicatesRepository repo, _Adapter adapter) = _repo(200, ok);
      await repo.mergeTracks(baseUrl: _base, absorbedId: 'a', survivorId: 'b');
      expect(adapter.calls.single.uri.toString(), '$_api/track/a/merge');
    });

    test('409 merge.mbid_conflict es un resultado cerrado propio', () async {
      final (AdminDuplicatesRepository repo, _) = _repo(
        409,
        _problem('merge.mbid_conflict'),
      );
      final MergeResult result = await repo.mergeArtists(
        baseUrl: _base,
        absorbedId: 'a',
        survivorId: 'b',
      );
      expect((result as MergeFailed).failure, MergeFailure.mbidConflict);
    });

    test('merge.conflict sigue siendo conflict, no mbidConflict', () async {
      final (AdminDuplicatesRepository repo, _) = _repo(
        409,
        _problem('merge.conflict'),
      );
      final MergeResult result = await repo.mergeArtists(
        baseUrl: _base,
        absorbedId: 'a',
        survivorId: 'b',
      );
      expect((result as MergeFailed).failure, MergeFailure.conflict);
    });
  });

  test('historial de pistas: pide kind=track por parámetro', () async {
    final (AdminDuplicatesRepository repo, _Adapter adapter) = _repo(
      200,
      <String, dynamic>{'items': <Object>[], 'next_cursor': null},
    );
    await repo.fetchTrackMerges(baseUrl: _base, limit: 5);
    expect(
      adapter.calls.single.uri.toString(),
      '$_api/merges?kind=track&limit=5',
    );
  });
}
