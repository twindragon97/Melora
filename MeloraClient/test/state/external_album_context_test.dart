// M10 v2 C7 (D-215): el contexto `external_album` en el dominio, el outbox y
// recently-played. Los nombres de campo del cuerpo (`context.id`,
// `context.title`) siguen el diseño §8.2; el servidor (S7) los confirma.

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

  test('el outbox serializa external_album con browse id y título', () {
    final PendingListen pending = pendingWith(
      const PlaybackContext.externalAlbum(
        browseId: 'MPREb_abc',
        title: 'Live Album',
      ),
    );

    expect(pending.toJson()['context'], <String, Object?>{
      'kind': 'external_album',
      'id': 'MPREb_abc',
      'title': 'Live Album',
    });
    final PendingListen reloaded = PendingListen.fromJson(pending.toJson());
    expect(reloaded.contextKind, 'external_album');
    expect(reloaded.contextTitle, 'Live Album');
  });

  test('los demás contextos no llevan título', () {
    expect(
      pendingWith(const PlaybackContext.playlist('p-1')).toJson()['context'],
      <String, Object?>{'kind': 'playlist', 'id': 'p-1'},
    );
    expect(
      pendingWith(const PlaybackContext.likedSongs()).toJson()['context'],
      <String, Object?>{'kind': 'liked_songs'},
    );
  });

  Map<String, dynamic> body(List<Map<String, dynamic>> entries) =>
      <String, dynamic>{'items': entries};

  Map<String, dynamic> externalEntry() => <String, dynamic>{
    'kind': 'external_album',
    'external_album': <String, dynamic>{
      'browse_id': 'MPREb_abc',
      'title': 'Live Album',
    },
    'last_played_at': '2026-10-18T10:00:00Z',
  };

  test('recently-played acepta la tarjeta external_album', () {
    final RecentContext item = parseRecentlyPlayed(
      body(<Map<String, dynamic>>[externalEntry()]),
    ).single;

    expect(item.kind, RecentContextKind.externalAlbum);
    expect(item.id, 'MPREb_abc');
    expect(item.title, 'Live Album');
    expect(item.artistName, isNull);
  });

  test('external_album sin su objeto es inválida', () {
    expect(
      () => parseRecentlyPlayed(
        body(<Map<String, dynamic>>[
          <String, dynamic>{
            'kind': 'external_album',
            'last_played_at': '2026-10-18T10:00:00Z',
          },
        ]),
      ),
      throwsFormatException,
    );
  });

  test('un kind desconocido junto a external_album se salta', () {
    final List<RecentContext> items = parseRecentlyPlayed(
      body(<Map<String, dynamic>>[
        <String, dynamic>{
          'kind': 'podcast',
          'last_played_at': '2026-10-18T11:00:00Z',
        },
        externalEntry(),
      ]),
    );

    expect(items.map((RecentContext c) => c.kind), <RecentContextKind>[
      RecentContextKind.externalAlbum,
    ]);
  });
}
