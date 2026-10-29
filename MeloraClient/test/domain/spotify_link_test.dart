// U-C1 (M20 §1.1): la regla con la que el cliente detecta un enlace de
// Spotify. Es la misma que aplica el servidor; el cliente sólo detecta.

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/domain/spotify_import.dart';

const String _id = '37i9dQZF1DX82Gpe9CVsdC';

const SpotifyLink _playlist = SpotifyLink(
  kind: SpotifyLinkKind.playlist,
  id: _id,
);
const SpotifyLink _album = SpotifyLink(kind: SpotifyLinkKind.album, id: _id);
const SpotifyLink _track = SpotifyLink(kind: SpotifyLinkKind.track, id: _id);

void main() {
  group('parseSpotifyLink', () {
    final Map<String, SpotifyLink> valid = <String, SpotifyLink>{
      'https://open.spotify.com/playlist/$_id': _playlist,
      'open.spotify.com/playlist/$_id': _playlist,
      'https://open.spotify.com/intl-es/playlist/$_id': _playlist,
      'https://open.spotify.com/intl-pt-br/album/$_id': _album,
      'https://open.spotify.com/playlist/$_id?si=abc123def456': _playlist,
      'https://open.spotify.com/intl-es/track/$_id?si=x#frag': _track,
      'https://open.spotify.com/album/$_id': _album,
      'https://open.spotify.com/track/$_id': _track,
      'spotify:playlist:$_id': _playlist,
      'spotify:album:$_id': _album,
      'spotify:track:$_id': _track,
      '  https://open.spotify.com/playlist/$_id  ': _playlist,
    };
    valid.forEach((String input, SpotifyLink expected) {
      test('acepta "$input"', () {
        expect(parseSpotifyLink(input), expected);
        expect(isSpotifyLink(input), isTrue);
      });
    });

    final List<String> invalid = <String>[
      'https://open.spotify.com/artist/$_id',
      'https://open.spotify.com/episode/$_id',
      'https://open.spotify.com/show/$_id',
      'spotify:artist:$_id',
      'spotify:episode:$_id',
      'spotify:show:$_id',
      'https://evil.example.com/open.spotify.com/playlist/$_id',
      'https://evil.example.com/playlist/$_id',
      'https://open.spotify.com.evil.example/playlist/$_id',
      'https://spotify.link/abc123',
      'http://open.spotify.com/playlist/$_id',
      'https://open.spotify.com/playlist/',
      'https://open.spotify.com/playlist/short',
      'https://open.spotify.com/playlist/${_id}X',
      'https://open.spotify.com/intl-/playlist/$_id',
      'spotify:playlist:abc123',
      'bohemian rhapsody',
      '',
      'https://open.spotify.com/playlist/$_id?${'a' * 600}',
    ];
    for (final String input in invalid) {
      test('rechaza (${input.length} caracteres) "${_shorten(input)}"', () {
        expect(parseSpotifyLink(input), isNull);
        expect(isSpotifyLink(input), isFalse);
      });
    }
  });
}

String _shorten(String text) =>
    text.length > 70 ? '${text.substring(0, 70)}...' : text;
