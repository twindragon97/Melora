// M9 C1: el contexto `playlist` en el dominio, el outbox y recently-played.

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/recently_played_repository.dart';
import 'package:melora_client/domain/playback_context.dart';
import 'package:melora_client/domain/recent_context.dart';
import 'package:melora_client/state/listen_accumulator.dart';
import 'package:melora_client/state/listen_outbox.dart';

void main() {
  const String playlistId = '123e4567-e89b-42d3-a456-426614174009';

  test('el outbox serializa el contexto playlist con su id', () {
    final PendingListen pending = PendingListen.fromCompleted(
      CompletedListen(
        clientListenId: 'listen-1',
        trackId: 'track-1',
        startedAt: DateTime.utc(2026, 10, 16),
        playedMs: 95000,
        durationMs: 190000,
        context: const PlaybackContext.playlist(playlistId),
      ),
    );

    expect(pending.toJson()['context'], <String, Object?>{
      'kind': 'playlist',
      'id': playlistId,
    });
    expect(PendingListen.fromJson(pending.toJson()).contextKind, 'playlist');
  });

  Map<String, dynamic> body(Map<String, dynamic> entry) => <String, dynamic>{
    'items': <Map<String, dynamic>>[entry],
  };

  test('recently-played acepta una entrada playlist', () {
    final List<RecentContext> items = parseRecentlyPlayed(
      body(<String, dynamic>{
        'kind': 'playlist',
        'playlist': <String, dynamic>{
          'id': playlistId,
          'name': 'Gym',
          'track_count': 24,
        },
        'last_played_at': '2026-10-16T10:00:00Z',
      }),
    );

    expect(items.single.kind, RecentContextKind.playlist);
    expect(items.single.id, playlistId);
    expect(items.single.title, 'Gym');
    expect(items.single.artistName, isNull);
  });

  test('recently-played: playlist sin objeto playlist es inválida', () {
    expect(
      () => parseRecentlyPlayed(
        body(<String, dynamic>{
          'kind': 'playlist',
          'last_played_at': '2026-10-16T10:00:00Z',
        }),
      ),
      throwsFormatException,
    );
  });

  test('recently-played: un kind desconocido sigue siendo inválido', () {
    expect(
      () => parseRecentlyPlayed(
        body(<String, dynamic>{
          'kind': 'podcast',
          'last_played_at': '2026-10-16T10:00:00Z',
        }),
      ),
      throwsFormatException,
    );
  });
}
