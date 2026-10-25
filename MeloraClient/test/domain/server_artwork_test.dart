import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/domain/server_artwork.dart';

Map<String, Object?> _wire({Map<String, Object?> override = const {}}) => {
  'artwork_id': '8a3c-uuid',
  'state': 'available',
  'blurhash': 'LEHV6nWB2yk8pyo0adR*.7kCMdnj',
  'inherited': 'album',
  'url': '/api/v1/media/artwork/8a3c-uuid/{profile}?ticket=abc',
  'expires_at': '2026-10-26T10:00:00Z',
  ...override,
};

void main() {
  group('ServerArtwork.tryParse', () {
    test('lee un objeto bien formado', () {
      final artwork = ServerArtwork.tryParse(_wire())!;
      expect(artwork.artworkId, '8a3c-uuid');
      expect(artwork.state, ServerArtworkState.available);
      expect(artwork.blurhash, 'LEHV6nWB2yk8pyo0adR*.7kCMdnj');
      expect(
        artwork.urlTemplate,
        '/api/v1/media/artwork/8a3c-uuid/{profile}?ticket=abc',
      );
      expect(artwork.expiresAt, DateTime.utc(2026, 10, 26, 10));
    });

    test('lee cada estado', () {
      for (final entry in {
        'available': ServerArtworkState.available,
        'pending': ServerArtworkState.pending,
        'unavailable': ServerArtworkState.unavailable,
      }.entries) {
        final artwork = ServerArtwork.tryParse(
          _wire(override: {'state': entry.key}),
        );
        expect(artwork!.state, entry.value, reason: entry.key);
      }
    });

    test('un estado desconocido o ausente es pending', () {
      expect(
        ServerArtwork.tryParse(_wire(override: {'state': 'exploded'}))!.state,
        ServerArtworkState.pending,
      );
      expect(
        ServerArtwork.tryParse(_wire(override: {'state': 7}))!.state,
        ServerArtworkState.pending,
      );
      expect(
        ServerArtwork.tryParse({'artwork_id': 'x'})!.state,
        ServerArtworkState.pending,
      );
    });

    test('blurhash null o ausente da null', () {
      expect(
        ServerArtwork.tryParse(_wire(override: {'blurhash': null}))!.blurhash,
        isNull,
      );
      final withoutKey = _wire()..remove('blurhash');
      expect(ServerArtwork.tryParse(withoutKey)!.blurhash, isNull);
    });

    test('url null (unavailable) da plantilla null', () {
      final artwork = ServerArtwork.tryParse(
        _wire(override: {'state': 'unavailable', 'url': null}),
      )!;
      expect(artwork.urlTemplate, isNull);
    });

    test('una cadena, null o un mapa vacio dan null sin lanzar', () {
      expect(ServerArtwork.tryParse('8a3c-uuid'), isNull);
      expect(ServerArtwork.tryParse(null), isNull);
      expect(ServerArtwork.tryParse(<String, Object?>{}), isNull);
      expect(ServerArtwork.tryParse(42), isNull);
      expect(ServerArtwork.tryParse(<Object?>[]), isNull);
    });

    test('sin artwork_id, o con uno que no es cadena, da null', () {
      expect(ServerArtwork.tryParse(_wire()..remove('artwork_id')), isNull);
      expect(
        ServerArtwork.tryParse(_wire(override: {'artwork_id': null})),
        isNull,
      );
      expect(
        ServerArtwork.tryParse(_wire(override: {'artwork_id': 12})),
        isNull,
      );
      expect(
        ServerArtwork.tryParse(_wire(override: {'artwork_id': ''})),
        isNull,
      );
    });

    test('ignora un campo desconocido', () {
      final withExtra = ServerArtwork.tryParse(
        _wire(
          override: {
            'kind': 'cover',
            'nested': {'a': 1},
          },
        ),
      );
      expect(withExtra, ServerArtwork.tryParse(_wire()));
    });

    test('campos con tipo inesperado se tratan como ausentes', () {
      final artwork = ServerArtwork.tryParse(
        _wire(override: {'blurhash': 5, 'url': [], 'expires_at': 'no-fecha'}),
      )!;
      expect(artwork.blurhash, isNull);
      expect(artwork.urlTemplate, isNull);
      expect(artwork.expiresAt, isNull);
    });
  });
}
