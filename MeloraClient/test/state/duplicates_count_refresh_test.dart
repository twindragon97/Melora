// M24d: el recuento de la fila de entrada (01) se vuelve a pedir tras cada
// cambio que lo mueve en el servidor: merge, descarte y deshacer el descarte.
// La pantalla de perfil sigue montada debajo de la ruta empujada, así que el
// proveedor `autoDispose` no se recrea solo al volver atrás.

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/admin_duplicates_repository.dart';
import 'package:melora_client/domain/user.dart';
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

Map<String, dynamic> _side(int n) => <String, dynamic>{
  'id': _id(n),
  'title': 'Thunderstruck',
  'artist_name': 'AC/DC',
  'duration_ms': 264000,
  'version_type': 'original',
  'artwork': null,
  'has_audio': false,
  'is_downloading': false,
};

final DuplicatePair _pair = DuplicatePair.fromJson(<String, dynamic>{
  'pair_key': '${_id(1)}:${_id(2)}',
  'a': _side(1),
  'b': _side(2),
  'signals': <Map<String, dynamic>>[
    <String, dynamic>{'kind': 'same_title_artist', 'duration_delta_ms': 0},
  ],
});

class _Repo implements AdminDuplicatesRepository {
  int countReads = 0;

  @override
  Future<DuplicatesPageResult> fetchTrackPairs({
    required String baseUrl,
    String? cursor,
    int limit = 25,
  }) async {
    if (limit == 1) {
      countReads++;
    }
    return DuplicatesPageLoaded(
      pairs: limit == 1 ? <DuplicatePair>[] : <DuplicatePair>[_pair],
      nextCursor: null,
      total: 1,
    );
  }

  @override
  Future<DuplicateChangeResult> dismiss({
    required String baseUrl,
    required String aId,
    required String bId,
  }) async => DuplicateChangeResult.done;

  @override
  Future<DuplicateChangeResult> undismiss({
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

/// Un contenedor con el recuento y la lista ya leídos y escuchados, como los
/// deja el perfil con la pantalla de duplicados empujada encima.
Future<(ProviderContainer, _Repo)> _open() async {
  final _Repo repo = _Repo();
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
  container.listen(duplicatesCountProvider, (_, _) {});
  container.listen(adminDuplicatesProvider, (_, _) {});
  await _settle();
  expect(repo.countReads, 1);
  return (container, repo);
}

void main() {
  test('un merge exitoso vuelve a pedir el recuento', () async {
    final (ProviderContainer container, _Repo repo) = await _open();
    container.read(adminDuplicatesProvider.notifier).leaveAfterMerge(_pair);
    await _settle();
    expect(repo.countReads, 2);
  });

  test('un descarte confirmado vuelve a pedir el recuento', () async {
    final (ProviderContainer container, _Repo repo) = await _open();
    container.read(adminDuplicatesProvider.notifier).dismiss(_pair);
    await _settle();
    expect(repo.countReads, 2);
  });

  test('deshacer el descarte vuelve a pedir el recuento', () async {
    final (ProviderContainer container, _Repo repo) = await _open();
    final AdminDuplicatesController controller = container.read(
      adminDuplicatesProvider.notifier,
    );
    controller.dismiss(_pair);
    await _settle();
    expect(repo.countReads, 2);
    controller.undo();
    await _settle();
    expect(repo.countReads, 3);
  });
}
