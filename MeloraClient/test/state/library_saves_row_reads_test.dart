// El like en las listas de filas con `user_state`: detalle de playlist, historial
// y filas locales de búsqueda adoptan lo que dice el servidor sobre el like de
// cada fila, con el mismo criterio que Liked: manda una lectura enviada después
// de la última escritura, y una escritura en vuelo no se pisa.

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/catalog_responses.dart';
import 'package:melora_client/data/api/history_repository.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/data/api/playlists_repository.dart';
import 'package:melora_client/data/api/search_repository.dart';
import 'package:melora_client/data/api/search_responses.dart';
import 'package:melora_client/state/history_controller.dart';
import 'package:melora_client/state/library_saves_controller.dart';
import 'package:melora_client/state/playlists_controller.dart';
import 'package:melora_client/state/search_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';

import '../support/fake_library_saves_repository.dart';
import '../support/fake_playlists_repository.dart';
import '../support/fake_search_repository.dart';
import '../support/fake_signed_in_session.dart';
import '../support/search_screen_fixtures.dart';

/// La fila de la pista `t-1` tal como la sirve el servidor cuando otro
/// dispositivo le dio like.
TrackListItemResponse _rowLikedElsewhere() {
  final Map<String, dynamic> json = localTrackRowFixture();
  (json['user_state'] as Map<String, dynamic>)['is_liked'] = true;
  return TrackListItemResponse.fromJson(json);
}

class _PlaylistWithLikedRow extends FakePlaylistsRepository {
  @override
  Future<PlaylistsResult<PlaylistDetail>> get({
    required String baseUrl,
    required String playlistId,
  }) async => PlaylistsSuccess<PlaylistDetail>(
    PlaylistDetail(
      summary: FakePlaylistsRepository.summary(playlistId),
      totalDurationMs: 0,
      items: <PlaylistEntry>[
        PlaylistEntry(
          itemId: 'i-1',
          addedAt: DateTime.utc(2026, 10, 1),
          row: _rowLikedElsewhere(),
        ),
      ],
    ),
    revision: 1,
  );
}

class _HistoryWithLikedRow implements HistoryRepository {
  @override
  Future<HistoryResult> fetchPage({
    required String baseUrl,
    String? cursor,
  }) async => HistorySuccess(
    HistoryPageResponse(
      items: <HistoryItemResponse>[
        HistoryItemResponse(
          listenId: 'l-1',
          playedAt: DateTime.utc(2026, 10, 16, 12),
          row: _rowLikedElsewhere(),
        ),
      ],
      nextCursor: null,
    ),
  );
}

/// Cada camino de lectura: cómo se dispara y espera su carga.
final Map<String, Future<void> Function(ProviderContainer)> _reads =
    <String, Future<void> Function(ProviderContainer)>{
      'detalle de playlist': (ProviderContainer container) => container
          .read(playlistsControllerProvider.notifier)
          .openDetail('pl-1'),
      // Leerlo lo construye y éste se recarga solo (sesión iniciada): una
      // `reload()` explícita encima invalidaría esa carga por generación.
      'historial': (ProviderContainer container) async {
        container.read(historyControllerProvider.notifier);
        await pumpEventQueue();
      },
      'búsqueda (filas locales)': (ProviderContainer container) async {
        container.read(searchControllerProvider.notifier)
          ..setQuery('thunder')
          ..flushPending();
        await pumpEventQueue();
      },
    };

void main() {
  late FakeLibrarySavesRepository server;
  late ProviderContainer container;

  Future<void> start() async {
    FakeSignedInSession.userId = 'user-a';
    server = FakeLibrarySavesRepository();
    container = ProviderContainer(
      overrides: [
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        librarySavesRepositoryProvider.overrideWithValue(server),
        toastSchedulerProvider.overrideWithValue((_, _) {}),
        playlistsRepositoryProvider.overrideWithValue(_PlaylistWithLikedRow()),
        historyRepositoryProvider.overrideWithValue(_HistoryWithLikedRow()),
        searchRepositoryProvider.overrideWithValue(
          FakeSearchRepository(
            ({required String query, required SearchType type}) async =>
                SearchSuccess(
                  SearchResponse(
                    query: query,
                    type: type,
                    topResult: null,
                    tracks: SearchBucket(
                      onYourServer: <TrackListItemResponse>[
                        _rowLikedElsewhere(),
                      ],
                      notOnYourServerYet: const [],
                    ),
                    artists: const SearchBucket(
                      onYourServer: [],
                      notOnYourServerYet: [],
                    ),
                    albums: const SearchBucket(
                      onYourServer: [],
                      notOnYourServerYet: [],
                    ),
                    externalStatus: ExternalStatus.ok,
                  ),
                ),
          ),
        ),
      ],
    );
    addTearDown(container.dispose);
    container.listen(librarySavesControllerProvider, (_, _) {});
    await pumpEventQueue();
  }

  LibrarySavesController saves() =>
      container.read(librarySavesControllerProvider.notifier);
  bool isLiked() => container
      .read(librarySavesControllerProvider)
      .isTrackLiked('t-1', rowSaysLiked: false);

  for (final MapEntry<String, Future<void> Function(ProviderContainer)> read
      in _reads.entries) {
    group(read.key, () {
      test('un like hecho en otro dispositivo gana al override al releer', () async {
        await start();
        await saves().unlike('t-1');
        expect(isLiked(), isFalse);

        await read.value(container);

        expect(isLiked(), isTrue);
      });

      test('con la escritura en vuelo, la relectura no pisa el override', () async {
        await start();
        final Completer<void> gate = Completer<void>();
        server.writeGate = gate.future;
        final Future<LibrarySavesErrorCode?> write = saves().unlike('t-1');

        await read.value(container);

        expect(isLiked(), isFalse);
        gate.complete();
        await write;
      });
    });
  }
}
