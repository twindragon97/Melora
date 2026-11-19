// M24d-2 C7-2: el estado de la lista de duplicados de artistas.

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/admin_duplicates_repository.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/state/admin_duplicate_artists.dart';
import 'package:melora_client/state/admin_duplicates.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';

import '../support/fake_signed_in_session.dart';

class _Session extends FakeSignedInSession {
  @override
  SessionState build() => super.build().copyWith(
    permissions: const <Permission>{Permission.catalogCorrect},
  );
}

String _id(int n) => '00000000-0000-0000-0000-${n.toString().padLeft(12, '0')}';

DuplicateArtistPair _pair(int n) {
  final int a = n * 2;
  final int b = n * 2 + 1;
  return DuplicateArtistPair.fromJson(<String, dynamic>{
    'pair_key': '${_id(a)}:${_id(b)}',
    'a': <String, dynamic>{
      'id': _id(a),
      'name': 'AC/DC',
      'artwork': null,
      'track_count': 3,
    },
    'b': <String, dynamic>{
      'id': _id(b),
      'name': 'ACDC',
      'artwork': null,
      'track_count': 1,
    },
    'signals': <Map<String, dynamic>>[
      <String, dynamic>{'kind': 'same_title_artist', 'duration_delta_ms': 0},
    ],
  });
}

DuplicatesArtistPageLoaded _page(List<int> ns, {String? next, int? total}) =>
    DuplicatesArtistPageLoaded(
      pairs: <DuplicateArtistPair>[for (final int n in ns) _pair(n)],
      nextCursor: next,
      total: total ?? ns.length,
    );

class _Repo implements AdminDuplicatesRepository {
  /// Respuestas a `fetchArtistPairs` en orden; la última se repite.
  List<DuplicatesPageResult> pages = <DuplicatesPageResult>[_page(<int>[])];
  final List<String?> cursors = <String?>[];
  DuplicateChangeResult dismissResult = DuplicateChangeResult.done;
  DuplicateChangeResult undismissResult = DuplicateChangeResult.done;
  int dismissCalls = 0;
  int undismissCalls = 0;
  int trackFetches = 0;

  @override
  Future<DuplicatesPageResult> fetchArtistPairs({
    required String baseUrl,
    String? cursor,
    int limit = 25,
  }) async {
    cursors.add(cursor);
    final int index = cursors.length - 1;
    return pages[index < pages.length ? index : pages.length - 1];
  }

  @override
  Future<DuplicatesPageResult> fetchTrackPairs({
    required String baseUrl,
    String? cursor,
    int limit = 25,
  }) async {
    trackFetches++;
    return const DuplicatesPageFailure();
  }

  @override
  Future<DuplicateChangeResult> dismissArtists({
    required String baseUrl,
    required String aId,
    required String bId,
  }) {
    dismissCalls++;
    return Future.value(dismissResult);
  }

  @override
  Future<DuplicateChangeResult> undismissArtists({
    required String baseUrl,
    required String aId,
    required String bId,
  }) async {
    undismissCalls++;
    return undismissResult;
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

Future<void> _settle() async {
  for (int i = 0; i < 5; i++) {
    await Future<void>.delayed(Duration.zero);
  }
}

Future<(ProviderContainer, _Repo)> _open(
  List<DuplicatesPageResult> pages,
) async {
  final _Repo repo = _Repo()..pages = pages;
  final ProviderContainer container = ProviderContainer(
    overrides: <Override>[
      sessionControllerProvider.overrideWith(_Session.new),
      adminDuplicatesRepositoryProvider.overrideWithValue(repo),
      toastSchedulerProvider.overrideWithValue(
        (Duration _, void Function() onElapsed) {},
      ),
    ],
  );
  addTearDown(container.dispose);
  container.listen(adminDuplicateArtistsProvider, (_, _) {});
  await _settle();
  return (container, repo);
}

ArtistDuplicatesState _read(ProviderContainer c) =>
    c.read(adminDuplicateArtistsProvider);

AdminDuplicateArtistsController _ctl(ProviderContainer c) =>
    c.read(adminDuplicateArtistsProvider.notifier);

void main() {
  group('carga', () {
    test('con datos', () async {
      final (ProviderContainer c, _) = await _open(<DuplicatesPageResult>[
        _page(<int>[1, 2, 3, 4, 5, 6, 7], total: 7),
      ]);
      expect(_read(c).load, DuplicatesLoad.loaded);
      expect(_read(c).pairs, hasLength(7));
      expect(_read(c).total, 7);
      expect(_read(c).isEmpty, isFalse);
    });

    test('vacía', () async {
      final (ProviderContainer c, _) = await _open(<DuplicatesPageResult>[
        _page(<int>[]),
      ]);
      expect(_read(c).load, DuplicatesLoad.loaded);
      expect(_read(c).isEmpty, isTrue);
    });

    test('error', () async {
      final (ProviderContainer c, _) = await _open(<DuplicatesPageResult>[
        const DuplicatesPageFailure(),
      ]);
      expect(_read(c).load, DuplicatesLoad.failed);
      expect(_read(c).isForbidden, isFalse);
    });

    test('403', () async {
      final (ProviderContainer c, _) = await _open(<DuplicatesPageResult>[
        const DuplicatesPageForbidden(),
      ]);
      expect(_read(c).load, DuplicatesLoad.failed);
      expect(_read(c).isForbidden, isTrue);
    });

    test('una página de pistas es un fallo de carga, no una lista', () async {
      final (ProviderContainer c, repo) = await _open(<DuplicatesPageResult>[
        const DuplicatesPageLoaded(
          pairs: <DuplicatePair>[],
          nextCursor: null,
          total: 3,
        ),
      ]);
      expect(_read(c).load, DuplicatesLoad.failed);
      expect(_read(c).pairs, isEmpty);
      expect(_read(c).total, 0);
      expect(repo.trackFetches, 0);
    });
  });

  group('paginación', () {
    test('añade la página siguiente sin duplicar', () async {
      final (ProviderContainer c, repo) = await _open(<DuplicatesPageResult>[
        _page(<int>[1, 2, 3, 4, 5, 6, 7], next: 'c1', total: 10),
        _page(<int>[7, 8, 9, 10], total: 10),
      ]);
      await _ctl(c).loadMore();
      expect(repo.cursors, <String?>[null, 'c1']);
      expect(_read(c).pairs, hasLength(10));
      expect(_read(c).nextCursor, isNull);
      expect(_read(c).isLoadingMore, isFalse);
    });

    test('un fallo al paginar deja la lista visible', () async {
      final (ProviderContainer c, _) = await _open(<DuplicatesPageResult>[
        _page(<int>[1, 2, 3, 4, 5, 6, 7], next: 'c1', total: 10),
        const DuplicatesPageFailure(),
      ]);
      await _ctl(c).loadMore();
      expect(_read(c).load, DuplicatesLoad.loaded);
      expect(_read(c).pairs, hasLength(7));
      expect(_read(c).isLoadingMore, isFalse);
    });
  });

  group('descarte', () {
    test('saca la fila en el acto y el deshacer la devuelve', () async {
      final (ProviderContainer c, repo) = await _open(<DuplicatesPageResult>[
        _page(<int>[1, 2, 3, 4, 5, 6, 7]),
      ]);
      final DuplicateArtistPair target = _read(c).pairs.first;
      _ctl(c).dismiss(target);
      expect(_read(c).leaving, <String>{target.pairKey});
      expect(_read(c).undoable?.pairKey, target.pairKey);
      expect(_read(c).total, 6);
      await _settle();
      expect(repo.dismissCalls, 1);
      _ctl(c).finishLeaving(target.pairKey);
      expect(_read(c).pairs, hasLength(6));

      _ctl(c).undo();
      await _settle();
      expect(_read(c).pairs, hasLength(7));
      expect(_read(c).leaving, isEmpty);
      expect(_read(c).undoable, isNull);
      expect(_read(c).total, 7);
      expect(repo.undismissCalls, 1);
      expect(_read(c).marks, isEmpty);
    });

    test('si el servidor falla la fila vuelve con marca', () async {
      final (ProviderContainer c, repo) = await _open(<DuplicatesPageResult>[
        _page(<int>[1, 2, 3, 4, 5, 6, 7]),
      ]);
      repo.dismissResult = DuplicateChangeResult.failed;
      final DuplicateArtistPair target = _read(c).pairs.first;
      _ctl(c).dismiss(target);
      await _settle();
      expect(_read(c).leaving, isEmpty);
      expect(_read(c).pairs, hasLength(7));
      expect(_read(c).marks[target.pairKey], DuplicateMark.dismissFailed);
      expect(_read(c).undoable, isNull);
      expect(_read(c).total, 7);
    });

    test('un 404 devuelve la fila marcada como cambiada', () async {
      final (ProviderContainer c, repo) = await _open(<DuplicatesPageResult>[
        _page(<int>[1, 2, 3, 4, 5, 6, 7]),
      ]);
      repo.dismissResult = DuplicateChangeResult.pairGone;
      final DuplicateArtistPair target = _read(c).pairs.first;
      _ctl(c).dismiss(target);
      await _settle();
      expect(_read(c).marks[target.pairKey], DuplicateMark.changed);
      expect(_read(c).pairChanged, isTrue);
    });

    test('un undismiss que falla deja marca', () async {
      final (ProviderContainer c, repo) = await _open(<DuplicatesPageResult>[
        _page(<int>[1, 2, 3, 4, 5, 6, 7]),
      ]);
      final DuplicateArtistPair target = _read(c).pairs.first;
      _ctl(c).dismiss(target);
      await _settle();
      repo.undismissResult = DuplicateChangeResult.failed;
      _ctl(c).undo();
      await _settle();
      expect(_read(c).marks[target.pairKey], DuplicateMark.undoFailed);
    });

    test('una lectura vieja no resucita un par descartado', () async {
      final (ProviderContainer c, _) = await _open(<DuplicatesPageResult>[
        _page(<int>[1, 2, 3, 4, 5, 6, 7]),
      ]);
      final DuplicateArtistPair target = _read(c).pairs.first;
      _ctl(c).dismiss(target);
      await _settle();
      await _ctl(c).refresh();
      expect(
        _read(c).pairs.map((DuplicateArtistPair p) => p.pairKey),
        isNot(contains(target.pairKey)),
      );
    });
  });
}
