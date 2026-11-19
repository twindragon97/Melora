// M24d-2 C9: el recuento de la fila «Duplicates» suma pistas y artistas, es
// `null` si falla cualquiera de los dos, y los dos controladores lo invalidan.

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

class _SessionWithoutPermission extends FakeSignedInSession {
  @override
  SessionState build() =>
      super.build().copyWith(permissions: const <Permission>{});
}

String _id(int n) => '00000000-0000-0000-0000-${n.toString().padLeft(12, '0')}';

final DuplicateArtistPair _artistPair = DuplicateArtistPair.fromJson(
  <String, dynamic>{
    'pair_key': '${_id(1)}:${_id(2)}',
    'a': <String, dynamic>{
      'id': _id(1),
      'name': 'AC/DC',
      'artwork': null,
      'track_count': 3,
    },
    'b': <String, dynamic>{
      'id': _id(2),
      'name': 'ACDC',
      'artwork': null,
      'track_count': 1,
    },
    'signals': <Map<String, dynamic>>[
      <String, dynamic>{'kind': 'same_name', 'duration_delta_ms': null},
    ],
  },
);

class _Repo implements AdminDuplicatesRepository {
  _Repo({this.tracksFail = false, this.artistsFail = false});

  static const int trackTotal = 3;
  static const int artistTotal = 2;
  final bool tracksFail;
  final bool artistsFail;
  int trackCountReads = 0;
  int artistCountReads = 0;

  @override
  Future<DuplicatesPageResult> fetchTrackPairs({
    required String baseUrl,
    String? cursor,
    int limit = 25,
  }) async {
    if (limit == 1) {
      trackCountReads++;
    }
    if (tracksFail) {
      return const DuplicatesPageFailure();
    }
    return const DuplicatesPageLoaded(
      pairs: <DuplicatePair>[],
      nextCursor: null,
      total: trackTotal,
    );
  }

  @override
  Future<DuplicatesPageResult> fetchArtistPairs({
    required String baseUrl,
    String? cursor,
    int limit = 25,
  }) async {
    if (limit == 1) {
      artistCountReads++;
    }
    if (artistsFail) {
      return const DuplicatesPageFailure();
    }
    return DuplicatesArtistPageLoaded(
      pairs: limit == 1 ? const <DuplicateArtistPair>[] : [_artistPair],
      nextCursor: null,
      total: artistTotal,
    );
  }

  @override
  Future<DuplicateChangeResult> dismissArtists({
    required String baseUrl,
    required String aId,
    required String bId,
  }) async => DuplicateChangeResult.done;

  @override
  Future<DuplicateChangeResult> undismissArtists({
    required String baseUrl,
    required String aId,
    required String bId,
  }) async => DuplicateChangeResult.done;

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

Future<void> _settle() async {
  for (int i = 0; i < 5; i++) {
    await Future<void>.delayed(Duration.zero);
  }
}

ProviderContainer _container(
  _Repo repo, {
  SessionController Function()? session,
}) {
  final ProviderContainer container = ProviderContainer(
    overrides: <Override>[
      sessionControllerProvider.overrideWith(session ?? _Session.new),
      adminDuplicatesRepositoryProvider.overrideWithValue(repo),
      toastSchedulerProvider.overrideWithValue(
        (Duration _, void Function() onElapsed) {},
      ),
    ],
  );
  addTearDown(container.dispose);
  return container;
}

Future<int?> _count(ProviderContainer container) async {
  container.listen(duplicatesCountProvider, (_, _) {});
  await _settle();
  return container.read(duplicatesCountProvider).value;
}

void main() {
  test('suma pistas y artistas', () async {
    final ProviderContainer container = _container(_Repo());
    expect(await _count(container), 5);
  });

  test('si falla el de artistas, es null y no suma las pistas', () async {
    final ProviderContainer container = _container(_Repo(artistsFail: true));
    expect(await _count(container), isNull);
  });

  test('si falla el de pistas, es null y no suma los artistas', () async {
    final ProviderContainer container = _container(_Repo(tracksFail: true));
    expect(await _count(container), isNull);
  });

  test('sin permiso no se pide nada', () async {
    final _Repo repo = _Repo();
    final ProviderContainer container = _container(
      repo,
      session: _SessionWithoutPermission.new,
    );
    expect(await _count(container), isNull);
    expect(repo.trackCountReads, 0);
    expect(repo.artistCountReads, 0);
  });

  test('fusionar un par de artistas vuelve a pedir el recuento', () async {
    final _Repo repo = _Repo();
    final ProviderContainer container = _container(repo);
    container.listen(adminDuplicateArtistsProvider, (_, _) {});
    await _count(container);
    expect(repo.artistCountReads, 1);
    container
        .read(adminDuplicateArtistsProvider.notifier)
        .leaveAfterMerge(_artistPair);
    await _settle();
    expect(repo.artistCountReads, 2);
    expect(repo.trackCountReads, 2);
  });

  test('descartar un par de artistas vuelve a pedir el recuento', () async {
    final _Repo repo = _Repo();
    final ProviderContainer container = _container(repo);
    container.listen(adminDuplicateArtistsProvider, (_, _) {});
    await _count(container);
    container.read(adminDuplicateArtistsProvider.notifier).dismiss(_artistPair);
    await _settle();
    expect(repo.artistCountReads, 2);
    expect(repo.trackCountReads, 2);
  });

  test('deshacer el descarte de artistas vuelve a pedir el recuento', () async {
    final _Repo repo = _Repo();
    final ProviderContainer container = _container(repo);
    container.listen(adminDuplicateArtistsProvider, (_, _) {});
    await _count(container);
    final AdminDuplicateArtistsController controller = container.read(
      adminDuplicateArtistsProvider.notifier,
    );
    controller.dismiss(_artistPair);
    await _settle();
    controller.undo();
    await _settle();
    expect(repo.artistCountReads, 3);
  });
}
