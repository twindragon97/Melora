/// Pruebas de `DioArtworkTicketsRepository` (m27-artwork §1.8, C2b): lotes,
/// fusión en el almacén, id desconocido, errores y forma exacta del cuerpo.
library;

import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/artwork_tickets.dart';
import 'package:melora_client/domain/server_artwork.dart';
import 'package:melora_client/state/artwork_store.dart';

/// Responde con `respond` y guarda los cuerpos recibidos.
class _RecordingAdapter implements HttpClientAdapter {
  _RecordingAdapter(this.respond);

  final ({int? status, Object? body, Map<String, String> headers}) Function(
    Map<String, dynamic> requestBody,
    int callIndex,
  )
  respond;
  final List<Map<String, dynamic>> bodies = <Map<String, dynamic>>[];

  @override
  void close({bool force = false}) {}

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    final Map<String, dynamic> body = options.data as Map<String, dynamic>;
    final int index = bodies.length;
    bodies.add(body);
    final reply = respond(body, index);
    if (reply.status == null) {
      throw DioException.connectionError(
        requestOptions: options,
        reason: 'sin red',
      );
    }
    return ResponseBody.fromString(
      jsonEncode(reply.body),
      reply.status!,
      headers: <String, List<String>>{
        Headers.contentTypeHeader: <String>[Headers.jsonContentType],
        for (final MapEntry<String, String> h in reply.headers.entries)
          h.key: <String>[h.value],
      },
    );
  }
}

List<String> _idsOf(Map<String, dynamic> body) =>
    ((body['items'] as List).single as Map)['artwork_ids']
        .cast<String>()
        .toList();

Map<String, dynamic> _element(String id, {String state = 'available'}) =>
    <String, dynamic>{
      'artwork_id': id,
      'state': state,
      'blurhash': state == 'available' ? 'LEHV6nWB2yk8' : null,
      'url': 'https://x/{profile}?ticket=$id',
      'expires_at': '2030-01-01T00:00:00Z',
    };

({int? status, Object? body, Map<String, String> headers}) _ok(
  Map<String, dynamic> request,
) => (
  status: 200,
  body: <String, dynamic>{
    'artworks': <Map<String, dynamic>>[
      for (final String id in _idsOf(request)) _element(id),
    ],
  },
  headers: const <String, String>{},
);

({
  ProviderContainer container,
  DioArtworkTicketsRepository repo,
  _RecordingAdapter adapter,
})
_setup(
  ({int? status, Object? body, Map<String, String> headers}) Function(
    Map<String, dynamic>,
    int,
  )
  respond,
) {
  final ProviderContainer container = ProviderContainer();
  addTearDown(container.dispose);
  final Dio dio = Dio(
    BaseOptions(validateStatus: (int? s) => s != null && s < 300),
  );
  final _RecordingAdapter adapter = _RecordingAdapter(respond);
  dio.httpClientAdapter = adapter;
  final ArtworkStore store = container.read(artworkStoreProvider.notifier);
  final DioArtworkTicketsRepository repo = DioArtworkTicketsRepository(
    dio,
    currentEpoch: () => store.epoch,
    mergeIfEpoch: store.mergeAllIfEpoch,
  );
  return (container: container, repo: repo, adapter: adapter);
}

void main() {
  test('el cuerpo es exactamente items[{kind, artwork_ids}]', () async {
    final s = _setup((Map<String, dynamic> r, int i) => _ok(r));
    await s.repo.renew(baseUrl: 'http://melora.test/', artworkIds: ['a', 'b']);

    expect(s.adapter.bodies.single, <String, dynamic>{
      'items': <Map<String, dynamic>>[
        <String, dynamic>{
          'kind': 'artwork',
          'artwork_ids': <String>['a', 'b'],
        },
      ],
    });
  });

  test('parte en lotes de 200 y fusiona todos', () async {
    final s = _setup((Map<String, dynamic> r, int i) => _ok(r));
    final List<String> ids = <String>[
      for (int i = 0; i < 450; i++) 'id$i',
      'id0', // repetido: no se pide dos veces
    ];

    final ArtworkRenewalResult result = await s.repo.renew(
      baseUrl: 'http://melora.test',
      artworkIds: ids,
    );

    expect(s.adapter.bodies.map((b) => _idsOf(b).length), <int>[200, 200, 50]);
    expect((result as ArtworkRenewalSuccess).mergedCount, 450);
    expect(s.container.read(artworkStoreProvider), hasLength(450));
  });

  test('un id desconocido llega pending y se fusiona', () async {
    final s = _setup(
      (Map<String, dynamic> r, int i) => (
        status: 200,
        body: <String, dynamic>{
          'artworks': <Map<String, dynamic>>[
            _element('known'),
            _element('ghost', state: 'pending'),
          ],
        },
        headers: const <String, String>{},
      ),
    );

    await s.repo.renew(
      baseUrl: 'http://melora.test',
      artworkIds: ['known', 'ghost'],
    );

    final store = s.container.read(artworkStoreProvider);
    expect(store['known']?.state, ServerArtworkState.available);
    expect(store['known']?.blurhash, 'LEHV6nWB2yk8');
    expect(store['ghost']?.state, ServerArtworkState.pending);
    expect(store['ghost']?.urlTemplate, isNotNull);
  });

  test('error de red: el almacén queda intacto y no lanza', () async {
    final s = _setup(
      (r, i) => (status: null, body: null, headers: const <String, String>{}),
    );
    s.container.read(artworkStoreProvider.notifier).mergeAll(<ServerArtwork>[
      const ServerArtwork(artworkId: 'a', state: ServerArtworkState.pending),
    ]);
    final before = s.container.read(artworkStoreProvider);

    final ArtworkRenewalResult result = await s.repo.renew(
      baseUrl: 'http://melora.test',
      artworkIds: ['a'],
    );

    expect(
      (result as ArtworkRenewalFailure).code,
      ArtworkRenewalErrorCode.network,
    );
    expect(identical(s.container.read(artworkStoreProvider), before), isTrue);
  });

  test('429 respeta Retry-After y detiene los lotes siguientes', () async {
    final s = _setup(
      (Map<String, dynamic> r, int i) => i == 0
          ? _ok(r)
          : (
              status: 429,
              body: <String, dynamic>{'code': 'rate_limited'},
              headers: const <String, String>{'retry-after': '7'},
            ),
    );

    final ArtworkRenewalResult result = await s.repo.renew(
      baseUrl: 'http://melora.test',
      artworkIds: <String>[for (int i = 0; i < 450; i++) 'id$i'],
    );

    final ArtworkRenewalFailure failure = result as ArtworkRenewalFailure;
    expect(failure.code, ArtworkRenewalErrorCode.rateLimited);
    expect(failure.retryAfter, const Duration(seconds: 7));
    expect(s.adapter.bodies, hasLength(2));
    expect(s.container.read(artworkStoreProvider), hasLength(200));
  });

  test('cuerpo inválido: invalidResponse y almacén intacto', () async {
    final s = _setup(
      (r, i) => (
        status: 200,
        body: <String, dynamic>{'nope': 1},
        headers: const <String, String>{},
      ),
    );

    final ArtworkRenewalResult result = await s.repo.renew(
      baseUrl: 'http://melora.test',
      artworkIds: ['a'],
    );

    expect(
      (result as ArtworkRenewalFailure).code,
      ArtworkRenewalErrorCode.invalidResponse,
    );
    expect(s.container.read(artworkStoreProvider), isEmpty);
  });
}
