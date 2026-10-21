// M10, arreglo de revisión: la relectura de Liked Songs.
//
// Fija: un sondeo que sale mientras se relee no vuelve con rangos de la
// apertura anterior sobre la lista nueva, y un fallo a partir de la segunda
// página no tira lo que ya había cargado.

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/domain/bulk.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/state/liked_songs_controller.dart';
import 'package:melora_client/state/server_catalog_controller.dart';
import 'package:melora_client/state/session_controller.dart';

import '../support/fake_library_saves_repository.dart';
import '../support/fake_signed_in_session.dart';
import '../support/playlist_download_fakes.dart';
import '../support/playlist_rows.dart';

/// El doble pagina de 50 en 50: la página 2 se pide con el cursor `'50'`.
const String _secondPageCursor = '50';

List<LikedTrackEntry> _entries(int count, {Set<int> queued = const <int>{}}) =>
    <LikedTrackEntry>[
      for (int i = 0; i < count; i++)
        LikedTrackEntry(
          addedAt: DateTime.utc(2026, 10, 18),
          row: buildPlaylistEntry(
            'liked-track-$i',
            'track-$i',
            availability: queued.contains(i)
                ? Availability.queued
                : Availability.available,
          ).row,
        ),
    ];

void main() {
  late FakeLibrarySavesRepository server;
  late ManualPollScheduler scheduler;
  late ProviderContainer container;
  late LikedSongsController controller;

  setUp(() async {
    FakeSignedInSession.userId = 'user-a';
    server = FakeLibrarySavesRepository(
      likedEntries: _entries(60, queued: <int>{55}),
    );
    scheduler = ManualPollScheduler();
    container = ProviderContainer(
      overrides: [
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        librarySavesRepositoryProvider.overrideWithValue(server),
        albumPollSchedulerProvider.overrideWithValue(scheduler.call),
      ],
    );
    addTearDown(container.dispose);
    controller = container.read(likedSongsControllerProvider.notifier);
    await controller.reload();
    server.likedTracksCursors.clear();
  });

  LikedSongsState state() => container.read(likedSongsControllerProvider);

  test('un sondeo que sale durante la relectura no aplica los rangos de la '
      'apertura anterior sobre la lista nueva', () async {
    // La pantalla se abre: arma el tick con la página 2 (fila viva) de antes.
    controller.attachPolling();
    expect(scheduler.scheduled, hasLength(1));
    // La lista ha encogido a una sola página: los rangos viejos (50..60) ya no
    // caben en ella.
    server.likedEntries = _entries(50, queued: <int>{5});
    final Completer<void> reloadGate = server.holdNextLikedRead =
        Completer<void>();
    final Future<void> reloading = controller.reload();
    final Completer<void> pollGate = server.holdNextLikedRead =
        Completer<void>();

    scheduler.fireLast();
    reloadGate.complete();
    await reloading;
    // El sondeo, si salió, contesta la última.
    server.holdNextLikedRead = null;
    pollGate.complete();
    await pumpEventQueue();

    expect(state().entries, hasLength(50));
    expect(
      server.likedTracksCursors,
      isNot(contains(_secondPageCursor)),
      reason: 'durante la relectura no se sondea',
    );
  });

  test('un fallo en la segunda página de una relectura conserva lo que había '
      'cargado, con su sondeo', () async {
    server.failLikedTracksAtCursor = _secondPageCursor;

    await controller.reload();

    expect(state().entries, hasLength(60));
    expect(state().error, LibrarySavesErrorCode.network);
    expect(state().isLoading, isFalse);
    expect(state().hasLoaded, isTrue);
    // Las páginas anteriores siguen siendo las que sabe sondear: la fila viva
    // de la página 2 arma un tick.
    controller.attachPolling();
    expect(scheduler.scheduled, isNotEmpty);
    server.failLikedTracksAtCursor = null;
    scheduler.fireLast();
    await pumpEventQueue();
    expect(server.likedTracksCursors, contains(_secondPageCursor));
  });

  test('al volver la lista anterior se reaplica un Download llegado durante '
      'la relectura', () async {
    server.failLikedTracksAtCursor = _secondPageCursor;
    final Completer<void> gate = server.holdNextLikedRead = Completer<void>();
    final Future<void> reloading = controller.reload();

    controller.applyDownloadResult(
      'track-40',
      queuedDownloadResponse,
      sessionGeneration: controller.sessionGeneration,
    );
    gate.complete();
    await reloading;

    expect(state().entries, hasLength(60));
    expect(
      state().entries
          .singleWhere((LikedTrackEntry e) => e.row.track.id == 'track-40')
          .row
          .availability,
      Availability.queued,
    );
  });

  test('si falla la segunda página de la primera carga se queda la primera '
      '(no hay nada anterior que devolver)', () async {
    final ProviderContainer fresh = ProviderContainer(
      overrides: [
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        librarySavesRepositoryProvider.overrideWithValue(
          FakeLibrarySavesRepository(likedEntries: _entries(60))
            ..failLikedTracksAtCursor = _secondPageCursor,
        ),
        albumPollSchedulerProvider.overrideWithValue(scheduler.call),
      ],
    );
    addTearDown(fresh.dispose);

    await fresh.read(likedSongsControllerProvider.notifier).reload();

    final LikedSongsState loaded = fresh.read(likedSongsControllerProvider);
    expect(loaded.entries, hasLength(50));
    expect(loaded.error, LibrarySavesErrorCode.network);
  });

  test(
    'refreshHeader pide una sola fila, actualiza el lote y no toca la lista',
    () async {
      final List<LikedTrackEntry> before = state().entries;
      expect(state().activeBulk, isNull);
      server.likedActiveBulk = const ActiveBulk(
        id: 'bulk-1',
        state: BulkState.inProgress,
      );
      server.likedTracksCursors.clear();
      server.likedTracksLimits.clear();

      await controller.refreshHeader();

      expect(server.likedTracksCursors, <String?>[null]);
      expect(server.likedTracksLimits, <int?>[1]);
      expect(state().activeBulk?.id, 'bulk-1');
      expect(identical(state().entries, before), isTrue);
      expect(state().entries, hasLength(60));
    },
  );

  test(
    'refreshHeader con un lote vivo rearma el sondeo que la lista sola no tenia',
    () async {
      server.likedEntries = _entries(10);
      await controller.reload();
      controller.attachPolling();
      expect(scheduler.scheduled, isEmpty, reason: 'sin filas vivas ni lote');
      server.likedActiveBulk = const ActiveBulk(
        id: 'bulk-1',
        state: BulkState.inProgress,
      );

      await controller.refreshHeader();

      expect(scheduler.scheduled, hasLength(1));
    },
  );

  test('refreshHeader no corta una relectura completa en curso', () async {
    final Completer<void> gate = server.holdNextLikedRead = Completer<void>();
    final Future<void> reloading = controller.reload();
    await controller.refreshHeader();
    gate.complete();
    await reloading;

    expect(state().entries, hasLength(60));
    expect(state().isLoading, isFalse);
    expect(state().hasLoaded, isTrue);
  });

  test(
    'refreshHeader: una respuesta vieja no pisa a una nueva (M19 C7d, L3)',
    () async {
      server.likedActiveBulk = const ActiveBulk(
        id: 'bulk-old',
        state: BulkState.inProgress,
      );
      final Completer<void> gate = server.holdNextLikedRead = Completer<void>();
      final Future<void> stale = controller.refreshHeader();
      server.likedActiveBulk = const ActiveBulk(
        id: 'bulk-new',
        state: BulkState.inProgress,
      );
      await controller.refreshHeader();
      expect(state().activeBulk?.id, 'bulk-new');

      gate.complete();
      await stale;

      expect(state().activeBulk?.id, 'bulk-new');
    },
  );

  test(
    'refreshHeader no reprograma el sondeo si ya hay un tick pendiente (M19 C7d, L3)',
    () async {
      server.likedEntries = _entries(10);
      await controller.reload();
      controller.attachPolling();
      server.likedActiveBulk = const ActiveBulk(
        id: 'bulk-1',
        state: BulkState.inProgress,
      );

      await controller.refreshHeader();
      expect(scheduler.scheduled, hasLength(1));
      await controller.refreshHeader();

      expect(scheduler.scheduled, hasLength(1));
    },
  );
}
