// Estado que depende del usuario (M14 CF3): al cambiar de usuario no puede
// quedar nada del anterior, ni claves en vuelo ni páginas con su `active_bulk`.

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/external_page_repository.dart';
import 'package:melora_client/data/api/search_responses.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/features/downloads/download_row_support.dart';
import 'package:melora_client/state/external_page_providers.dart';
import 'package:melora_client/state/session_controller.dart';

import '../support/fake_external_page_repository.dart';

User _user(String id) => User(
  id: id,
  username: id,
  displayName: id,
  email: '$id@melora.test',
  role: Role.listener,
  permissions: const <Permission>{},
  avatarArtworkId: null,
  memberSince: DateTime.utc(2026, 1, 1),
  trackCount: 0,
);

class _Session extends SessionController {
  User? _current = _user('a');

  void changeUser(User? user) {
    _current = user;
    state = build();
  }

  @override
  SessionState build() => SessionState(
    phase: ConnectionPhase.authenticated,
    server: const ServerInfo(
      serverName: 'Melora',
      url: 'http://melora.test',
      productId: 'melora',
      apiVersion: 'v1',
      minimumClientVersion: '1.0.0',
      authenticationRequired: true,
      serverVersion: '1.4.0',
      serverFeatures: <String>[],
    ),
    user: _current,
    permissions: const <Permission>{},
    rememberDevice: false,
    activeSessions: const <Session>[],
  );
}

void main() {
  test('un cambio de usuario vacía las claves de acciones en vuelo', () {
    final ProviderContainer container = ProviderContainer(
      overrides: [sessionControllerProvider.overrideWith(_Session.new)],
    );
    addTearDown(container.dispose);
    container.listen(downloadRowActionsInFlightProvider, (_, _) {});

    container.read(downloadRowActionsInFlightProvider.notifier).begin('job-1');
    expect(container.read(downloadRowActionsInFlightProvider), <String>{
      'job-1',
    });

    (container.read(sessionControllerProvider.notifier) as _Session).changeUser(
      _user('b'),
    );

    expect(container.read(downloadRowActionsInFlightProvider), isEmpty);
  });

  test('el end de otro usuario no libera la clave idéntica del nuevo', () {
    final ProviderContainer container = ProviderContainer(
      overrides: [sessionControllerProvider.overrideWith(_Session.new)],
    );
    addTearDown(container.dispose);
    container.listen(downloadRowActionsInFlightProvider, (_, _) {});
    final DownloadRowActionsInFlight inFlight = container.read(
      downloadRowActionsInFlightProvider.notifier,
    );

    final int? tokenOfA = inFlight.begin('job-1');
    (container.read(sessionControllerProvider.notifier) as _Session).changeUser(
      _user('b'),
    );
    final int? tokenOfB = inFlight.begin('job-1');
    inFlight.end('job-1', tokenOfA!);

    expect(container.read(downloadRowActionsInFlightProvider), <String>{
      'job-1',
    });
    inFlight.end('job-1', tokenOfB!);
    expect(container.read(downloadRowActionsInFlightProvider), isEmpty);
  });

  test(
    'la página del álbum externo se pide de nuevo para el usuario nuevo',
    () async {
      final FakeExternalPageRepository repository = FakeExternalPageRepository(
        albumResult: const ExternalPageFailure<ExternalAlbumPage>(
          ExternalPageError.network,
        ),
      );
      final ProviderContainer container = ProviderContainer(
        overrides: [
          sessionControllerProvider.overrideWith(_Session.new),
          externalPageRepositoryProvider.overrideWithValue(repository),
        ],
      );
      addTearDown(container.dispose);
      container.listen(externalAlbumPageProvider('MPREb_x'), (_, _) {});

      final ExternalPageResult<ExternalAlbumPage> first = await container.read(
        externalAlbumPageProvider('MPREb_x').future,
      );
      expect(first, isA<ExternalPageFailure<ExternalAlbumPage>>());

      repository.albumResult = const ExternalPageFailure<ExternalAlbumPage>(
        ExternalPageError.notFound,
      );
      (container.read(sessionControllerProvider.notifier) as _Session)
          .changeUser(_user('b'));
      final ExternalPageResult<ExternalAlbumPage> second = await container.read(
        externalAlbumPageProvider('MPREb_x').future,
      );

      expect(repository.albumCalls, <String>['MPREb_x', 'MPREb_x']);
      expect(
        (second as ExternalPageFailure<ExternalAlbumPage>).error,
        ExternalPageError.notFound,
      );
    },
  );
}
