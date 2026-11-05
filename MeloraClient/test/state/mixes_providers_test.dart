// M23b F6 (C-M1, C-M2): un fallo al abrir un mix no se queda guardado, y los
// proveedores de mixes sólo se relanzan cuando cambia el servidor o el usuario,
// no con cada rotación de token ni carga de sesiones activas.

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/mixes_repository.dart';
import 'package:melora_client/state/mixes_providers.dart';
import 'package:melora_client/state/session_controller.dart';

import '../support/fake_signed_in_session.dart';

class _Repository implements MixesRepository {
  int listCalls = 0;
  int homeCalls = 0;
  int detailCalls = 0;
  bool failDetail = false;

  @override
  Future<MixesResult<List<MixSummary>>> listMixes({
    required String baseUrl,
  }) async {
    listCalls++;
    return const MixesSuccess<List<MixSummary>>(<MixSummary>[]);
  }

  @override
  Future<MixesResult<MixDetail>> getMix({
    required String baseUrl,
    required String mixId,
  }) async {
    detailCalls++;
    if (failDetail) {
      return const MixesFailure<MixDetail>(MixesErrorCode.network);
    }
    return MixesSuccess<MixDetail>(
      MixDetail(
        summary: MixSummary(
          id: mixId,
          kind: MixKind.daily,
          slot: 1,
          generatedAt: DateTime.utc(2026, 11, 3),
          itemCount: 0,
          artistNames: const <String>[],
        ),
        version: 1,
        items: const [],
      ),
    );
  }

  @override
  Future<MixesResult<MixSummary>> startRadio({
    required String baseUrl,
    required RadioEntryKind entryKind,
    required String entryId,
  }) => throw UnimplementedError('startRadio');

  @override
  Future<MixesResult<HomeRecommendations>> homeRecommendations({
    required String baseUrl,
  }) async {
    homeCalls++;
    return const MixesSuccess<HomeRecommendations>(HomeRecommendations.empty);
  }
}

void main() {
  late _Repository repository;
  late ProviderContainer container;

  setUp(() {
    FakeSignedInSession.userId = 'user-a';
    repository = _Repository();
    container = ProviderContainer(
      overrides: [
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        mixesRepositoryProvider.overrideWithValue(repository),
      ],
    );
    addTearDown(container.dispose);
  });

  test('M1: tras un fallo, volver a abrir el mix vuelve a pedirlo', () async {
    repository.failDetail = true;
    final ProviderSubscription<AsyncValue<MixDetail>> first = container.listen(
      mixDetailProvider('a'),
      (_, _) {},
    );
    await expectLater(
      container.read(mixDetailProvider('a').future),
      throwsA(isA<MixesLoadException>()),
    );
    first.close();
    await Future<void>.delayed(Duration.zero);

    repository.failDetail = false;
    final MixDetail detail = await container.read(
      mixDetailProvider('a').future,
    );

    expect(detail.summary.id, 'a');
    expect(repository.detailCalls, 2);
  });

  test('M2: un cambio de sesiones activas o de token no relanza', () async {
    final ProviderSubscription<AsyncValue<Object?>> list = container.listen(
      mixesProvider,
      (_, _) {},
    );
    final ProviderSubscription<AsyncValue<Object?>> home = container.listen(
      homeRecommendationsProvider,
      (_, _) {},
    );
    addTearDown(list.close);
    addTearDown(home.close);
    await container.read(mixesProvider.future);
    await container.read(homeRecommendationsProvider.future);
    expect(repository.listCalls, 1);
    expect(repository.homeCalls, 1);

    final SessionController session = container.read(
      sessionControllerProvider.notifier,
    );
    final SessionState before = container.read(sessionControllerProvider);
    session.state = before.copyWith(rememberDevice: !before.rememberDevice);
    await container.read(mixesProvider.future);
    await container.read(homeRecommendationsProvider.future);

    expect(repository.listCalls, 1);
    expect(repository.homeCalls, 1);
  });

  test('M2: otro usuario en el mismo servidor sí relanza', () async {
    final ProviderSubscription<AsyncValue<Object?>> list = container.listen(
      mixesProvider,
      (_, _) {},
    );
    final ProviderSubscription<AsyncValue<Object?>> home = container.listen(
      homeRecommendationsProvider,
      (_, _) {},
    );
    addTearDown(list.close);
    addTearDown(home.close);
    await container.read(mixesProvider.future);
    await container.read(homeRecommendationsProvider.future);

    (container.read(sessionControllerProvider.notifier) as FakeSignedInSession)
        .signInAs('user-b');
    await container.read(mixesProvider.future);
    await container.read(homeRecommendationsProvider.future);

    expect(repository.listCalls, 2);
    expect(repository.homeCalls, 2);
  });
}
