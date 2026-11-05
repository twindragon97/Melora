// M22b, R103: la relectura silenciosa de Liked Songs (camino del aviso de
// loved). No encoge la lista mientras carga y no deja error visible si falla.

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/state/liked_songs_controller.dart';
import 'package:melora_client/state/session_controller.dart';

import '../support/fake_library_saves_repository.dart';
import '../support/fake_signed_in_session.dart';
import '../support/playlist_rows.dart';

List<LikedTrackEntry> _entries(int count) => <LikedTrackEntry>[
  for (int i = 0; i < count; i++)
    LikedTrackEntry(
      addedAt: DateTime.utc(2026, 10, 18),
      row: buildPlaylistEntry('liked-track-$i', 'track-$i').row,
    ),
];

void main() {
  late FakeLibrarySavesRepository server;
  late ProviderContainer container;
  late LikedSongsController controller;
  late List<int> lengths;

  setUp(() async {
    FakeSignedInSession.userId = 'user-a';
    server = FakeLibrarySavesRepository(likedEntries: _entries(120));
    container = ProviderContainer(
      overrides: [
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        librarySavesRepositoryProvider.overrideWithValue(server),
      ],
    );
    addTearDown(container.dispose);
    controller = container.read(likedSongsControllerProvider.notifier);
    await controller.reload();
    lengths = <int>[];
    container.listen<LikedSongsState>(
      likedSongsControllerProvider,
      (LikedSongsState? _, LikedSongsState next) =>
          lengths.add(next.entries.length),
    );
  });

  LikedSongsState state() => container.read(likedSongsControllerProvider);

  test(
    'la relectura silenciosa nunca baja de 120 filas y acaba con lo nuevo',
    () async {
      server.likedEntries = _entries(121);

      await controller.refreshInPlace();

      expect(
        lengths.every((int length) => length >= 120),
        isTrue,
        reason: '$lengths',
      );
      expect(state().entries, hasLength(121));
      expect(state().error, isNull);
      expect(state().isLoading, isFalse);
    },
  );

  test(
    'dos avisos seguidos: la lista acaba completa y con lo último',
    () async {
      server.likedEntries = _entries(121);
      final Completer<void> gate = server.holdNextLikedRead = Completer<void>();
      final Future<void> first = controller.refreshInPlace();
      server.likedEntries = _entries(122);
      final Future<void> second = controller.refreshInPlace();
      gate.complete();
      await Future.wait(<Future<void>>[first, second]);

      expect(
        lengths.every((int length) => length >= 120),
        isTrue,
        reason: '$lengths',
      );
      expect(state().entries, hasLength(122));
    },
  );

  test(
    'si falla una página, la lista anterior queda intacta y sin error',
    () async {
      final List<LikedTrackEntry> before = state().entries;
      server.likedEntries = _entries(121);
      server.failLikedTracksAtCursor = '50';

      await controller.refreshInPlace();

      expect(identical(state().entries, before), isTrue);
      expect(state().error, isNull);
      expect(state().isLoading, isFalse);
    },
  );

  test(
    'un cambio de usuario a mitad: la respuesta vieja no se aplica',
    () async {
      server.likedEntries = _entries(121);
      final Completer<void> gate = server.holdNextLikedRead = Completer<void>();
      final Future<void> reading = controller.refreshInPlace();
      (container.read(sessionControllerProvider.notifier)
              as FakeSignedInSession)
          .signInAs('user-b');
      gate.complete();
      await reading;

      expect(state().entries, isEmpty);
    },
  );
}
