// M10 C5: el contexto `liked_songs` en el dominio, el outbox y recently-played.

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/recently_played_repository.dart';
import 'package:melora_client/domain/playback_context.dart';
import 'package:melora_client/domain/recent_context.dart';
import 'package:melora_client/state/listen_accumulator.dart';
import 'package:melora_client/state/listen_outbox.dart';

void main() {
  PendingListen pendingWith(PlaybackContext context) =>
      PendingListen.fromCompleted(
        CompletedListen(
          clientListenId: 'listen-1',
          trackId: 'track-1',
          startedAt: DateTime.utc(2026, 10, 18),
          playedMs: 95000,
          durationMs: 190000,
          context: context,
        ),
      );

  test('el outbox serializa liked_songs en snake_case y sin id', () {
    final PendingListen pending = pendingWith(
      const PlaybackContext.likedSongs(),
    );

    expect(pending.toJson()['context'], <String, Object?>{
      'kind': 'liked_songs',
    });
    expect(PendingListen.fromJson(pending.toJson()).contextKind, 'liked_songs');
  });

  test('los demás contextos siguen viajando con su nombre de siempre', () {
    expect(
      pendingWith(const PlaybackContext.playlist('p-1')).toJson()['context'],
      <String, Object?>{'kind': 'playlist', 'id': 'p-1'},
    );
    expect(
      pendingWith(PlaybackContext.other).toJson()['context'],
      <String, Object?>{'kind': 'other'},
    );
  });

  Map<String, dynamic> body(Map<String, dynamic> entry) => <String, dynamic>{
    'items': <Map<String, dynamic>>[entry],
  };

  test('recently-played acepta la tarjeta liked_songs', () {
    final List<RecentContext> items = parseRecentlyPlayed(
      body(<String, dynamic>{
        'kind': 'liked_songs',
        'liked_songs': <String, dynamic>{'track_count': 12},
        'last_played_at': '2026-10-18T10:00:00Z',
      }),
    );

    expect(items.single.kind, RecentContextKind.likedSongs);
    expect(items.single.lastPlayedAt, DateTime.utc(2026, 10, 18, 10));
    expect(items.single.artistName, isNull);
  });

  test('recently-played: un id en liked_songs se ignora, no rompe', () {
    final List<RecentContext> items = parseRecentlyPlayed(
      body(<String, dynamic>{
        'kind': 'liked_songs',
        'id': 'no-deberia-estar',
        'liked_songs': <String, dynamic>{'track_count': 0},
        'last_played_at': '2026-10-18T10:00:00Z',
      }),
    );

    expect(items.single.kind, RecentContextKind.likedSongs);
    expect(items.single.id, isEmpty);
  });

  test('recently-played: liked_songs sin su objeto es inválida', () {
    expect(
      () => parseRecentlyPlayed(
        body(<String, dynamic>{
          'kind': 'liked_songs',
          'last_played_at': '2026-10-18T10:00:00Z',
        }),
      ),
      throwsFormatException,
    );
  });
}
