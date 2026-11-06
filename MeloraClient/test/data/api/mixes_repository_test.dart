/// M23b C1: `mixes_repository.dart` contra la forma que emiten
/// `routes/mixes.py` (`mix_summary_body`, detalle con filas planas de
/// `local_track_row`) y `routes/recommendations.py` (`album_summary_body`).
library;

import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/mixes_repository.dart';

import '../external_page_responses_test.dart' show catalogTrackRow;

class _FixedAdapter implements HttpClientAdapter {
  _FixedAdapter(this.statusCode, this.body);

  final int statusCode;
  final Object? body;
  RequestOptions? lastRequest;

  @override
  void close({bool force = false}) {}

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    lastRequest = options;
    return ResponseBody.fromString(
      body == null ? '' : jsonEncode(body),
      statusCode,
      headers: <String, List<String>>{
        Headers.contentTypeHeader: <String>[Headers.jsonContentType],
      },
    );
  }
}

const String _base = 'http://melora.test';
const String _mixId = '9b1d2f64-3c0e-4f0a-9a57-8d3e5c1a6b22';

({DioMixesRepository repository, _FixedAdapter adapter}) _repo(
  int status,
  Object? body,
) {
  final _FixedAdapter adapter = _FixedAdapter(status, body);
  final Dio dio = Dio(
    BaseOptions(validateStatus: (int? s) => s != null && s < 300),
  );
  dio.httpClientAdapter = adapter;
  return (repository: DioMixesRepository(dio), adapter: adapter);
}

Map<String, dynamic> _tile(String id) => <String, dynamic>{
  'artwork_id': id,
  'state': 'available',
  'blurhash': null,
  'url': 'http://melora.test/api/v1/artwork/$id',
  'expires_at': '2026-11-03T10:00:00Z',
};

Map<String, dynamic> _mix({
  String kind = 'daily',
  int slot = 1,
  List<Map<String, dynamic>>? artwork,
}) => <String, dynamic>{
  'id': _mixId,
  'kind': kind,
  'slot': slot,
  'generated_at': '2026-11-03T06:00:00Z',
  'item_count': 25,
  'artist_names': <String>['AC/DC', 'Avantasia'],
  'artwork': artwork ?? <Map<String, dynamic>>[],
};

Map<String, dynamic> _album() => <String, dynamic>{
  'id': 'al-1',
  'title': 'The Razors Edge',
  'release_date': '1990-09-24',
  'release_type': 'album',
  'edition': 'standard',
  'total_tracks': 9,
  'artwork': null,
};

/// Forma de §5.1 de `m23c-mixes.md`: los cuatro campos nuevos siempre
/// presentes.
Map<String, dynamic> _wireMix({
  required String kind,
  String? title,
  Map<String, dynamic>? seed,
  String origin = 'system',
  bool isFilling = false,
}) => <String, dynamic>{
  ..._mix(kind: kind, slot: 0),
  'title': title,
  'seed': seed,
  'origin': origin,
  'is_filling': isFilling,
};

void main() {
  group('M23c cable (§5.1, §5.2)', () {
    test('un mix de cada tipo nuevo con title, seed, origin e is_filling', () {
      final MixSummary artist = MixSummary.tryParse(
        _wireMix(
          kind: 'artist',
          title: 'AC/DC Mix',
          seed: <String, dynamic>{'kind': 'artist', 'name': 'AC/DC'},
        ),
      )!;
      final MixSummary genre = MixSummary.tryParse(
        _wireMix(
          kind: 'genre',
          title: 'Power Metal Mix',
          seed: <String, dynamic>{'kind': 'genre', 'name': 'Power Metal'},
        ),
      )!;
      final MixSummary radio = MixSummary.tryParse(
        _wireMix(
          kind: 'radio',
          title: 'AC/DC Radio',
          seed: <String, dynamic>{'kind': 'artist', 'name': 'AC/DC'},
          origin: 'on_demand',
          isFilling: true,
        ),
      )!;

      expect(artist.kind, MixKind.artist);
      expect(artist.title, 'AC/DC Mix');
      expect(artist.seed!.kind, 'artist');
      expect(artist.seed!.name, 'AC/DC');
      expect(artist.origin, MixOrigin.system);
      expect(artist.isFilling, isFalse);
      expect(genre.kind, MixKind.genre);
      expect(genre.seed!.name, 'Power Metal');
      expect(radio.kind, MixKind.radio);
      expect(radio.origin, MixOrigin.onDemand);
      expect(radio.isFilling, isTrue);
    });

    test('title null y seed null no descartan la fila', () {
      final MixSummary? mix = MixSummary.tryParse(_wireMix(kind: 'daily'));

      expect(mix, isNotNull);
      expect(mix!.title, isNull);
      expect(mix.seed, isNull);
    });

    test('servidor viejo sin los cuatro campos: reservas', () {
      final MixSummary mix = MixSummary.tryParse(_mix())!;

      expect(mix.title, isNull);
      expect(mix.seed, isNull);
      expect(mix.origin, MixOrigin.system);
      expect(mix.isFilling, isFalse);
    });

    test('un kind futuro se descarta aunque lleve seed y title', () async {
      final r = _repo(200, <String, dynamic>{
        'mixes': <Map<String, dynamic>>[
          _wireMix(kind: 'artist', title: 'A Mix'),
          _wireMix(
            kind: 'mood',
            title: 'Chill Mix',
            seed: <String, dynamic>{'kind': 'mood', 'name': 'Chill'},
          ),
          _wireMix(kind: 'radio', title: 'R', origin: 'on_demand'),
        ],
      });

      final result = await r.repository.listMixes(baseUrl: _base);

      final mixes = (result as MixesSuccess<List<MixSummary>>).value;
      expect(mixes.map((MixSummary m) => m.kind), <MixKind>[
        MixKind.artist,
        MixKind.radio,
      ]);
    });

    test('el detalle trae generation', () async {
      final r = _repo(200, <String, dynamic>{
        ..._wireMix(kind: 'genre', title: 'Power Metal Mix'),
        'version': 3,
        'generation': 7,
        'items': <Map<String, dynamic>>[],
      });

      final result = await r.repository.getMix(
        baseUrl: _base,
        mixId: _mixId,
      );

      final detail = (result as MixesSuccess<MixDetail>).value;
      expect(detail.generation, 7);
      expect(detail.summary.title, 'Power Metal Mix');
    });

    test('el detalle de servidor viejo no tiene generation', () async {
      final r = _repo(200, <String, dynamic>{
        ..._mix(),
        'version': 3,
        'items': <Map<String, dynamic>>[],
      });

      final result = await r.repository.getMix(
        baseUrl: _base,
        mixId: _mixId,
      );

      expect((result as MixesSuccess<MixDetail>).value.generation, isNull);
    });
  });

  group('listMixes', () {
    test('parsea los tres tipos, con teselas 0, 1 y 4', () async {
      final r = _repo(200, <String, dynamic>{
        'mixes': <Map<String, dynamic>>[
          _mix(artwork: <Map<String, dynamic>>[_tile('a')]),
          _mix(kind: 'discovery', slot: 0),
          _mix(
            kind: 'deep_cuts',
            slot: 0,
            artwork: <Map<String, dynamic>>[
              _tile('a'),
              _tile('b'),
              _tile('c'),
              _tile('d'),
            ],
          ),
        ],
      });

      final result = await r.repository.listMixes(baseUrl: '$_base/');

      expect(r.adapter.lastRequest!.uri.toString(), '$_base/api/v1/me/mixes');
      final mixes = (result as MixesSuccess<List<MixSummary>>).value;
      expect(mixes.map((MixSummary m) => m.kind), <MixKind>[
        MixKind.daily,
        MixKind.discovery,
        MixKind.deepCuts,
      ]);
      expect(mixes.map((MixSummary m) => m.artwork.length), <int>[1, 0, 4]);
      expect(mixes.first.itemCount, 25);
      expect(mixes.first.artistNames, <String>['AC/DC', 'Avantasia']);
      expect(mixes.first.generatedAt, DateTime.utc(2026, 11, 3, 6));
    });

    test('un kind desconocido se descarta sin lanzar', () async {
      final r = _repo(200, <String, dynamic>{
        'mixes': <Map<String, dynamic>>[
          _mix(kind: 'decade_throwback'),
          _mix(kind: 'discovery', slot: 0),
        ],
      });

      final result = await r.repository.listMixes(baseUrl: _base);

      final mixes = (result as MixesSuccess<List<MixSummary>>).value;
      expect(mixes.single.kind, MixKind.discovery);
    });

    test('un mix sin artwork ni nombres sale con listas vacías', () async {
      final Map<String, dynamic> raw = _mix()
        ..remove('artwork')
        ..remove('artist_names');
      final r = _repo(200, <String, dynamic>{
        'mixes': <Map<String, dynamic>>[raw],
      });

      final result = await r.repository.listMixes(baseUrl: _base);

      final mix = (result as MixesSuccess<List<MixSummary>>).value.single;
      expect(mix.artwork, isEmpty);
      expect(mix.artistNames, isEmpty);
    });

    test('un mix con un campo obligatorio ausente descarta solo ese', () async {
      final Map<String, dynamic> broken = _mix()..remove('generated_at');
      final r = _repo(200, <String, dynamic>{
        'mixes': <Map<String, dynamic>>[broken, _mix(kind: 'discovery')],
      });

      final result = await r.repository.listMixes(baseUrl: _base);

      expect(
        (result as MixesSuccess<List<MixSummary>>).value.single.kind,
        MixKind.discovery,
      );
    });

    test('404 (servidor sin la ruta) da lista vacía', () async {
      final r = _repo(404, <String, dynamic>{'code': 'not_found'});

      final result = await r.repository.listMixes(baseUrl: _base);

      expect(result, isA<MixesSuccess<List<MixSummary>>>());
      expect((result as MixesSuccess<List<MixSummary>>).value, isEmpty);
    });

    test('sin conexión es fallo de red', () async {
      final Dio dio = Dio()..httpClientAdapter = _ThrowingAdapter();
      final result = await DioMixesRepository(dio).listMixes(baseUrl: _base);

      expect(
        (result as MixesFailure<List<MixSummary>>).code,
        MixesErrorCode.network,
      );
    });
  });

  group('getMix', () {
    test('parsea resumen, versión y filas planas', () async {
      final r = _repo(200, <String, dynamic>{
        'version': 586,
        ..._mix(),
        'items': <Map<String, dynamic>>[catalogTrackRow()],
      });

      final result = await r.repository.getMix(baseUrl: _base, mixId: _mixId);

      expect(
        r.adapter.lastRequest!.uri.toString(),
        '$_base/api/v1/me/mixes/$_mixId',
      );
      final detail = (result as MixesSuccess<MixDetail>).value;
      expect(detail.version, 586);
      expect(detail.summary.kind, MixKind.daily);
      expect(detail.items.single.track.title, 'Thunderstruck');
    });

    test('una fila mala descarta solo esa fila', () async {
      final Map<String, dynamic> broken = catalogTrackRow()..remove('track');
      final r = _repo(200, <String, dynamic>{
        'version': 1,
        ..._mix(),
        'items': <dynamic>[broken, 'basura', catalogTrackRow()],
      });

      final result = await r.repository.getMix(baseUrl: _base, mixId: _mixId);

      expect((result as MixesSuccess<MixDetail>).value.items, hasLength(1));
    });

    test('404 mix.not_found es fallo notFound, no vacío', () async {
      final r = _repo(404, <String, dynamic>{'code': 'mix.not_found'});

      final result = await r.repository.getMix(baseUrl: _base, mixId: _mixId);

      expect((result as MixesFailure<MixDetail>).code, MixesErrorCode.notFound);
    });

    test('detalle con kind desconocido es respuesta inválida', () async {
      final r = _repo(200, <String, dynamic>{
        'version': 1,
        ..._mix(kind: 'decade_throwback'),
        'items': <dynamic>[],
      });

      final result = await r.repository.getMix(baseUrl: _base, mixId: _mixId);

      expect(
        (result as MixesFailure<MixDetail>).code,
        MixesErrorCode.invalidResponse,
      );
    });
  });

  group('homeRecommendations', () {
    test('con because presente', () async {
      final r = _repo(200, <String, dynamic>{
        'quick_picks': <Map<String, dynamic>>[catalogTrackRow()],
        'because_you_played': <String, dynamic>{
          'seed_artist_name': 'AC/DC',
          'is_new': true,
          'albums': <Map<String, dynamic>>[_album()],
        },
      });

      final result = await r.repository.homeRecommendations(baseUrl: _base);

      expect(
        r.adapter.lastRequest!.uri.toString(),
        '$_base/api/v1/me/recommendations/home',
      );
      final home = (result as MixesSuccess<HomeRecommendations>).value;
      expect(home.quickPicks, hasLength(1));
      expect(home.becauseYouPlayed!.seedArtistName, 'AC/DC');
      expect(home.becauseYouPlayed!.isNew, isTrue);
      expect(home.becauseYouPlayed!.albums.single.title, 'The Razors Edge');
    });

    test('con because null', () async {
      final r = _repo(200, <String, dynamic>{
        'quick_picks': <dynamic>[],
        'because_you_played': null,
      });

      final result = await r.repository.homeRecommendations(baseUrl: _base);

      final home = (result as MixesSuccess<HomeRecommendations>).value;
      expect(home.quickPicks, isEmpty);
      expect(home.becauseYouPlayed, isNull);
    });

    test('una fila mala de quick_picks descarta solo esa', () async {
      final Map<String, dynamic> broken = catalogTrackRow()
        ..remove('availability');
      final r = _repo(200, <String, dynamic>{
        'quick_picks': <Map<String, dynamic>>[broken, catalogTrackRow()],
        'because_you_played': null,
      });

      final result = await r.repository.homeRecommendations(baseUrl: _base);

      expect(
        (result as MixesSuccess<HomeRecommendations>).value.quickPicks,
        hasLength(1),
      );
    });

    test('404 da recomendaciones vacías', () async {
      final r = _repo(404, <String, dynamic>{'code': 'not_found'});

      final result = await r.repository.homeRecommendations(baseUrl: _base);

      final home = (result as MixesSuccess<HomeRecommendations>).value;
      expect(home.quickPicks, isEmpty);
      expect(home.becauseYouPlayed, isNull);
    });
  });

  group('startRadio (m23c §4.5)', () {
    Future<MixesResult<MixSummary>> start(
      ({DioMixesRepository repository, _FixedAdapter adapter}) r,
    ) => r.repository.startRadio(
      baseUrl: _base,
      entryKind: RadioEntryKind.track,
      entryId: 'track-1',
    );

    for (final int status in <int>[200, 202]) {
      test('$status: POST /me/radios con la entrada y devuelve el mix', () async {
        final r = _repo(status, <String, dynamic>{
          'mix': <String, dynamic>{
            ..._mix(kind: 'radio'),
            'item_count': 0,
            'is_filling': true,
            'origin': 'on_demand',
            'title': 'AC/DC Radio',
          },
        });

        final result = await start(r);

        expect(r.adapter.lastRequest!.method, 'POST');
        expect(r.adapter.lastRequest!.path, '$_base/api/v1/me/radios');
        expect(r.adapter.lastRequest!.data, <String, String>{
          'entry_kind': 'track',
          'entry_id': 'track-1',
        });
        final mix = (result as MixesSuccess<MixSummary>).value;
        expect(mix.kind, MixKind.radio);
        expect(mix.isFilling, isTrue);
        expect(mix.title, 'AC/DC Radio');
      });
    }

    test('409 conflict.radio_unavailable es radioUnavailable', () async {
      final r = _repo(409, <String, dynamic>{
        'code': 'conflict.radio_unavailable',
      });

      expect(
        (await start(r) as MixesFailure<MixSummary>).code,
        MixesErrorCode.radioUnavailable,
      );
    });

    test('un 409 con otro código no se confunde con Last.fm', () async {
      final r = _repo(409, <String, dynamic>{'code': 'conflict.other'});

      expect(
        (await start(r) as MixesFailure<MixSummary>).code,
        MixesErrorCode.unexpected,
      );
    });

    test('404 es notFound y 429 es rateLimited', () async {
      expect(
        (await start(_repo(404, <String, dynamic>{'code': 'x'}))
                as MixesFailure<MixSummary>)
            .code,
        MixesErrorCode.notFound,
      );
      expect(
        (await start(_repo(429, <String, dynamic>{'code': 'x'}))
                as MixesFailure<MixSummary>)
            .code,
        MixesErrorCode.rateLimited,
      );
    });

    test('429 rate_limit.radio_daily es radioDailyLimit', () async {
      expect(
        (await start(
                  _repo(429, <String, dynamic>{'code': 'rate_limit.radio_daily'}),
                )
                as MixesFailure<MixSummary>)
            .code,
        MixesErrorCode.radioDailyLimit,
      );
    });

    test('una respuesta sin mix es invalidResponse', () async {
      final r = _repo(202, <String, dynamic>{'ok': true});

      expect(
        (await start(r) as MixesFailure<MixSummary>).code,
        MixesErrorCode.invalidResponse,
      );
    });
  });
}

class _ThrowingAdapter implements HttpClientAdapter {
  @override
  void close({bool force = false}) {}

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    throw DioException.connectionError(
      requestOptions: options,
      reason: 'sin conexión',
    );
  }
}
