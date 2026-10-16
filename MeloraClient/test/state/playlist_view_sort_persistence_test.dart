// M9 C12 (D-184): el orden de vista de las playlists se recuerda en el
// dispositivo, por usuario. Con un doble del almacén: cambiar guarda, un
// controlador nuevo arranca con lo guardado, el usuario B no ve lo de A, lo
// corrupto vale el defecto y un fallo de almacén no rompe nada.

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/data/api/bootstrap_result.dart';
import 'package:melora_client/data/api/handshake_repository.dart';
import 'package:melora_client/data/api/login_result.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/state/playlist_view_sort.dart';
import 'package:melora_client/state/session_controller.dart';

import '../support/fake_auth_repository.dart';
import '../support/fake_handshake_repository.dart';
import '../support/fake_playlist_view_sort_store.dart';
import '../support/fake_record_store.dart';
import '../support/fake_token_store.dart';

const PlaylistViewSort _byTitleReversed = PlaylistViewSort(
  key: PlaylistViewSortKey.title,
  descending: true,
);

Future<ProviderContainer> _signedIn(
  FakePlaylistViewSortStore store, {
  String userId = 'user-joel',
}) async {
  final ProviderContainer container = ProviderContainer(
    overrides: [
      handshakeRepositoryProvider.overrideWithValue(
        FakeHandshakeRepository(alwaysSucceedingHandshakeHandler),
      ),
      authRepositoryProvider.overrideWithValue(
        FakeAuthRepository(
          alwaysReturning(LoginSuccess(buildLoginResponse(userId: userId))),
          bootstrapHandler: ({required String baseUrl}) async =>
              BootstrapSuccess(buildBootstrapResponse(userId: userId)),
        ),
      ),
      tokenStoreProvider.overrideWithValue(FakeTokenStore()),
      listenOutboxStoreProvider.overrideWithValue(FakeRecordStore()),
      playlistViewSortStoreProvider.overrideWithValue(store),
    ],
  );
  addTearDown(container.dispose);
  final SessionController session = container.read(
    sessionControllerProvider.notifier,
  );
  await session.connect('https://melora.test');
  await session.signIn(
    username: 'x',
    password: 'irrelevant-password',
    rememberDevice: true,
  );
  // Construye el controlador y deja correr su carga.
  container.read(playlistViewSortProvider);
  await Future<void>.delayed(Duration.zero);
  await Future<void>.delayed(Duration.zero);
  return container;
}

class _SwitchableSession extends SessionController {
  void becomeUser(String id) {
    state = state.copyWith(
      user: User(
        id: id,
        username: id,
        displayName: id,
        email: '$id@melora.test',
        role: Role.listener,
        permissions: const <Permission>{},
        avatarArtworkId: null,
        memberSince: DateTime.utc(2026),
        trackCount: 0,
      ),
    );
  }
}

/// Almacén cuya lectura espera a que el test la libere, para cambiar el orden
/// mientras la carga está en vuelo.
class _GatedStore extends FakePlaylistViewSortStore {
  final Completer<void> gate = Completer<void>();

  @override
  Future<String?> read(String userId) async {
    await gate.future;
    return super.read(userId);
  }
}

void main() {
  test('sin usuario, cambiar el orden no hace nada', () async {
    final FakePlaylistViewSortStore store = FakePlaylistViewSortStore();
    final ProviderContainer container = ProviderContainer(
      overrides: [playlistViewSortStoreProvider.overrideWithValue(store)],
    );
    addTearDown(container.dispose);
    container.read(playlistViewSortProvider);
    await Future<void>.delayed(Duration.zero);

    container
        .read(playlistViewSortProvider.notifier)
        .select('pl-1', PlaylistViewSortKey.title);
    await Future<void>.delayed(Duration.zero);

    expect(container.read(playlistViewSortProvider), isEmpty);
    expect(store.records, isEmpty);
  });

  test('cambiar el orden lo guarda para ese usuario', () async {
    final FakePlaylistViewSortStore store = FakePlaylistViewSortStore();
    final ProviderContainer container = await _signedIn(store);

    container
        .read(playlistViewSortProvider.notifier)
        .select('pl-1', PlaylistViewSortKey.title);
    container.read(playlistViewSortProvider.notifier).reverse('pl-1');
    await Future<void>.delayed(Duration.zero);

    expect(
      decodePlaylistViewSorts(store.records['user-joel']!)['pl-1'],
      _byTitleReversed,
    );
  });

  test('un controlador nuevo arranca con lo guardado', () async {
    final FakePlaylistViewSortStore store = FakePlaylistViewSortStore();
    store.records['user-joel'] = encodePlaylistViewSorts(
      <String, PlaylistViewSort>{'pl-1': _byTitleReversed},
    );

    final ProviderContainer container = await _signedIn(store);

    expect(container.read(playlistViewSortProvider)['pl-1'], _byTitleReversed);
  });

  test('el usuario B no ve lo de A, y lo de A sigue guardado', () async {
    final FakePlaylistViewSortStore store = FakePlaylistViewSortStore();
    final ProviderContainer a = await _signedIn(store);
    a
        .read(playlistViewSortProvider.notifier)
        .select('pl-1', PlaylistViewSortKey.album);
    await Future<void>.delayed(Duration.zero);

    final ProviderContainer b = await _signedIn(store, userId: 'user-ana');

    expect(b.read(playlistViewSortProvider), isEmpty);
    expect(
      decodePlaylistViewSorts(store.records['user-joel']!)['pl-1']?.key,
      PlaylistViewSortKey.album,
    );
  });

  test('JSON corrupto: vale el defecto, sin excepción', () async {
    final FakePlaylistViewSortStore store = FakePlaylistViewSortStore();
    store.records['user-joel'] = '{no es json';

    final ProviderContainer container = await _signedIn(store);

    expect(container.read(playlistViewSortProvider), isEmpty);
    expect(decodePlaylistViewSorts('[1,2]'), isEmpty);
    expect(
      decodePlaylistViewSorts(
        '{"a":{"key":"nope","reversed":false},'
        '"b":{"key":"album","reversed":true}}',
      ).keys,
      <String>['b'],
    );
  });

  test('un fallo de lectura no sobrescribe lo guardado', () async {
    final FakePlaylistViewSortStore store = FakePlaylistViewSortStore()
      ..readError = StateError('sin respuesta')
      ..records['user-joel'] = encodePlaylistViewSorts(
        <String, PlaylistViewSort>{'pl-1': _byTitleReversed},
      );
    final ProviderContainer container = await _signedIn(store);

    container
        .read(playlistViewSortProvider.notifier)
        .select('pl-2', PlaylistViewSortKey.duration);
    await Future<void>.delayed(Duration.zero);

    expect(store.writes, 0);
    expect(
      container.read(playlistViewSortProvider)['pl-2']?.key,
      PlaylistViewSortKey.duration,
    );
  });

  test('un fallo de escritura no rompe: el cambio sigue en memoria', () async {
    final FakePlaylistViewSortStore store = FakePlaylistViewSortStore()
      ..writeError = StateError('disco lleno');
    final ProviderContainer container = await _signedIn(store);

    container
        .read(playlistViewSortProvider.notifier)
        .select('pl-1', PlaylistViewSortKey.title);
    await Future<void>.delayed(Duration.zero);

    expect(store.writes, 1);
    expect(
      container.read(playlistViewSortProvider)['pl-1']?.key,
      PlaylistViewSortKey.title,
    );
  });

  test('el tope descarta las playlists más antiguas', () async {
    final FakePlaylistViewSortStore store = FakePlaylistViewSortStore();
    final ProviderContainer container = await _signedIn(store);
    final PlaylistViewSortController controller = container.read(
      playlistViewSortProvider.notifier,
    );

    for (int i = 0; i < PlaylistViewSortController.maxRemembered + 3; i++) {
      controller.select('pl-$i', PlaylistViewSortKey.title);
    }

    final Map<String, PlaylistViewSort> state = container.read(
      playlistViewSortProvider,
    );
    expect(state.length, PlaylistViewSortController.maxRemembered);
    expect(state.containsKey('pl-0'), isFalse);
    expect(state.containsKey('pl-502'), isTrue);
  });

  group('cambio de usuario sin invalidar el provider', () {
    ProviderContainer switchable(FakePlaylistViewSortStore store) {
      final ProviderContainer container = ProviderContainer(
        overrides: [
          sessionControllerProvider.overrideWith(_SwitchableSession.new),
          playlistViewSortStoreProvider.overrideWithValue(store),
        ],
      );
      addTearDown(container.dispose);
      return container;
    }

    Future<void> settle() async {
      for (int i = 0; i < 4; i++) {
        await Future<void>.delayed(Duration.zero);
      }
    }

    Future<_SwitchableSession> asUserA(ProviderContainer container) async {
      final _SwitchableSession session =
          container.read(sessionControllerProvider.notifier)
              as _SwitchableSession;
      session.becomeUser('user-joel');
      container.read(playlistViewSortProvider);
      await settle();
      container
          .read(playlistViewSortProvider.notifier)
          .select('pl-a', PlaylistViewSortKey.album);
      await settle();
      return session;
    }

    test(
      'lectura de B con éxito: nada de A ni en memoria ni escrito',
      () async {
        final FakePlaylistViewSortStore store = FakePlaylistViewSortStore();
        final ProviderContainer container = switchable(store);
        final _SwitchableSession session = await asUserA(container);
        store.records['user-ana'] = encodePlaylistViewSorts(
          <String, PlaylistViewSort>{'pl-b': _byTitleReversed},
        );

        session.becomeUser('user-ana');
        await settle();
        container
            .read(playlistViewSortProvider.notifier)
            .select('pl-b2', PlaylistViewSortKey.duration);
        await settle();

        expect(
          container.read(playlistViewSortProvider).keys,
          containsAll(<String>['pl-b', 'pl-b2']),
        );
        expect(
          container.read(playlistViewSortProvider),
          isNot(contains('pl-a')),
        );
        expect(
          decodePlaylistViewSorts(store.records['user-ana']!).keys,
          <String>['pl-b', 'pl-b2'],
        );
      },
    );

    test('lectura de B fallida: la memoria queda vacía', () async {
      final FakePlaylistViewSortStore store = FakePlaylistViewSortStore();
      final ProviderContainer container = switchable(store);
      final _SwitchableSession session = await asUserA(container);
      store.readError = StateError('sin respuesta');

      session.becomeUser('user-ana');
      await settle();

      expect(container.read(playlistViewSortProvider), isEmpty);
    });
  });

  test('un cambio durante la carga se escribe al terminar', () async {
    final _GatedStore store = _GatedStore();
    final ProviderContainer container = ProviderContainer(
      overrides: [
        sessionControllerProvider.overrideWith(_SwitchableSession.new),
        playlistViewSortStoreProvider.overrideWithValue(store),
      ],
    );
    addTearDown(container.dispose);
    (container.read(sessionControllerProvider.notifier) as _SwitchableSession)
        .becomeUser('user-joel');
    container.read(playlistViewSortProvider);
    await Future<void>.delayed(Duration.zero);

    container
        .read(playlistViewSortProvider.notifier)
        .select('pl-1', PlaylistViewSortKey.title);
    expect(store.writes, 0);
    store.gate.complete();
    for (int i = 0; i < 4; i++) {
      await Future<void>.delayed(Duration.zero);
    }

    expect(store.writes, 1);
    expect(
      decodePlaylistViewSorts(store.records['user-joel']!)['pl-1']?.key,
      PlaylistViewSortKey.title,
    );
  });
}
