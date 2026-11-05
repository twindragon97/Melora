// M22b, R103: la relectura silenciosa de Liked Songs (camino del aviso de
// loved). No encoge la lista mientras carga y no deja error visible si falla.

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/state/liked_songs_controller.dart';
import 'package:melora_client/state/session_controller.dart';

import '../support/fake_library_saves_repository.dart';
import '../support/fake_signed_in_session.dart';
import '../support/playlist_download_fakes.dart';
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

  test('R112: una relectura que acaba en medio de un reload de varias páginas '
      'no duplica filas y la lista refleja lo último', () async {
    final Completer<void> gate = Completer<void>();
    server.holdLikedReadAtCursor = '50';
    server.holdLikedReadAtCursorGate = gate;
    final Future<void> reloading = controller.reload();
    await pumpEventQueue();
    expect(state().isLoading, isTrue);
    server.likedEntries = _entries(121);

    await controller.refreshInPlace();
    gate.complete();
    await reloading;
    await pumpEventQueue();

    final List<String> ids = <String>[
      for (final LikedTrackEntry entry in state().entries) entry.row.track.id,
    ];
    expect(ids.toSet(), hasLength(ids.length), reason: 'ids repetidos');
    expect(ids, hasLength(121));
    expect(state().isLoading, isFalse);
  });

  test('R113: un resultado de descarga aplicado durante la relectura no se '
      'pierde', () async {
    final Completer<void> gate = server.holdNextLikedRead = Completer<void>();
    final Future<void> reading = controller.refreshInPlace();
    controller.applyDownloadResult(
      'track-0',
      queuedDownloadResponse,
      sessionGeneration: controller.sessionGeneration,
    );
    server.likedEntries = <LikedTrackEntry>[
      for (final LikedTrackEntry entry in _entries(120))
        entry.row.track.id == 'track-0'
            ? LikedTrackEntry(
                addedAt: entry.addedAt,
                row: buildPlaylistEntry(
                  'liked-track-0',
                  'track-0',
                  availability: Availability.queued,
                ).row,
              )
            : entry,
    ];
    gate.complete();
    await reading;

    expect(
      state().entries
          .firstWhere((LikedTrackEntry e) => e.row.track.id == 'track-0')
          .row
          .availability,
      Availability.queued,
    );
  });

  test(
    'R116: una pista que sólo está en la página que llega durante la '
    'relectura y se descarga a mitad: la relectura se vuelve a pedir',
    () async {
      // La pista nueva va la primera: la página 1 de la relectura se lee (y
      // queda congelada) antes del resultado de descarga.
      final List<LikedTrackEntry> withNewTrack = <LikedTrackEntry>[
        LikedTrackEntry(
          addedAt: DateTime.utc(2026, 10, 18),
          row: buildPlaylistEntry('liked-track-120', 'track-120').row,
        ),
        ..._entries(120),
      ];
      server.likedEntries = withNewTrack;
      final Completer<void> gate = server.holdNextLikedRead = Completer<void>();
      final Future<void> reading = controller.refreshInPlace();
      await pumpEventQueue();
      controller.applyDownloadResult(
        'track-120',
        queuedDownloadResponse,
        sessionGeneration: controller.sessionGeneration,
      );
      server.likedEntries = <LikedTrackEntry>[
        LikedTrackEntry(
          addedAt: DateTime.utc(2026, 10, 18),
          row: buildPlaylistEntry(
            'liked-track-120',
            'track-120',
            availability: Availability.queued,
          ).row,
        ),
        ..._entries(120),
      ];
      gate.complete();
      await reading;
      await pumpEventQueue();

      expect(
        state().entries
            .firstWhere((LikedTrackEntry e) => e.row.track.id == 'track-120')
            .row
            .availability,
        Availability.queued,
      );
    },
  );

  test('R117: un aviso durante el primer reload, antes de la primera página, '
      'se pospone y no se pierde', () async {
    final ProviderContainer fresh = ProviderContainer(
      overrides: [
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        librarySavesRepositoryProvider.overrideWithValue(server),
      ],
    );
    addTearDown(fresh.dispose);
    final LikedSongsController freshController = fresh.read(
      likedSongsControllerProvider.notifier,
    );
    final Completer<void> gate = server.holdNextLikedRead = Completer<void>();
    final Future<void> loading = freshController.reload();
    await pumpEventQueue();
    final LikedSongsState during = fresh.read(likedSongsControllerProvider);
    expect(during.hasLoaded, isFalse);
    expect(during.isLoading, isTrue);
    // Misma longitud, otra primera fila: el reload ya congeló su página 1.
    server.likedEntries = <LikedTrackEntry>[
      LikedTrackEntry(
        addedAt: DateTime.utc(2026, 10, 18),
        row: buildPlaylistEntry('liked-track-new', 'track-new').row,
      ),
      ..._entries(120).skip(1),
    ];

    await freshController.refreshInPlace();
    gate.complete();
    await loading;
    await pumpEventQueue();

    expect(
      fresh.read(likedSongsControllerProvider).entries.first.row.track.id,
      'track-new',
    );
  });

  test('R114: la relectura entera correcta borra un error viejo', () async {
    server.failLikedTracksAtCursor = '50';
    await controller.reload();
    expect(state().error, isNotNull);
    server.failLikedTracksAtCursor = null;

    await controller.refreshInPlace();

    expect(state().error, isNull);
    expect(state().entries, hasLength(120));
  });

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
