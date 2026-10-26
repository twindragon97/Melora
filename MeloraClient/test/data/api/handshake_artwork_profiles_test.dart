// Perfiles de carátula del handshake (`docs/specifications/m27-artwork.md`
// §2.4, pieza C1h): tolerantes, nunca lanzan.

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/handshake_response.dart';

Map<String, dynamic> _body() => <String, dynamic>{
  'product_id': kMeloraProductId,
  'api_version': 'v1',
  'minimum_client_version': '0.1.0',
  'authentication_required': true,
  'server_features': <String>[],
};

List<ArtworkProfile> _parse(Object? profiles) {
  return HandshakeResponse.fromJson(
    _body()..['artwork_profiles'] = profiles,
  ).artworkProfiles;
}

void main() {
  test('sin artwork_profiles (servidor antiguo): conjunto vacío', () {
    expect(HandshakeResponse.fromJson(_body()).artworkProfiles, isEmpty);
  });

  test('con la escalera completa: se conserva en orden', () {
    final List<ArtworkProfile> profiles = _parse(<Object>[
      <String, Object>{'name': 'p1', 'max_px': 192},
      <String, Object>{'name': 'p2', 'max_px': 320},
      <String, Object>{'name': 'p3', 'max_px': 480},
      <String, Object>{'name': 'p4', 'max_px': 720},
      <String, Object>{'name': 'p5', 'max_px': 1200},
    ]);
    expect(profiles.map((ArtworkProfile p) => p.name), <String>[
      'p1',
      'p2',
      'p3',
      'p4',
      'p5',
    ]);
    expect(profiles.last.maxPx, 1200);
  });

  test('malformado (no es lista, null, lista vacía): vacío sin lanzar', () {
    expect(_parse('nope'), isEmpty);
    expect(_parse(<String, Object>{'name': 'p1'}), isEmpty);
    expect(_parse(null), isEmpty);
    expect(_parse(<Object>[]), isEmpty);
  });

  test('entradas malformadas se descartan una a una', () {
    final List<ArtworkProfile> profiles = _parse(<Object?>[
      'p0',
      null,
      <String, Object>{'name': 'sin_px'},
      <String, Object>{'name': 'px_texto', 'max_px': '192'},
      <String, Object>{'name': '', 'max_px': 192},
      <String, Object>{'name': 'cero', 'max_px': 0},
      <String, Object>{'name': 'p1', 'max_px': 192},
    ]);
    expect(profiles.single.name, 'p1');
  });

  test('nombres que se saldrían del segmento se descartan, el resto queda', () {
    final List<ArtworkProfile> profiles = _parse(<Object>[
      <String, Object>{'name': '../x', 'max_px': 1},
      <String, Object>{'name': 'a/b', 'max_px': 2},
      <String, Object>{'name': '', 'max_px': 3},
      <String, Object>{'name': 'a' * 33, 'max_px': 4},
      <String, Object>{'name': 'ok_1-B', 'max_px': 5},
      <String, Object>{'name': 'a' * 32, 'max_px': 6},
    ]);
    expect(profiles.map((ArtworkProfile p) => p.name), <String>[
      'ok_1-B',
      'a' * 32,
    ]);
  });

  test('un campo desconocido de más no rompe el handshake ni los perfiles', () {
    final HandshakeResponse response = HandshakeResponse.fromJson(
      _body()
        ..['a_field_from_the_future'] = <String, Object>{'x': 1}
        ..['artwork_profiles'] = <Object>[
          <String, Object>{'name': 'p1', 'max_px': 192, 'future_key': true},
        ],
    );
    expect(response.productId, kMeloraProductId);
    expect(response.artworkProfiles.single.maxPx, 192);
  });
}
