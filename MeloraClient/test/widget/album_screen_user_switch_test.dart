// `AlbumScreen`: la última página buena es de un usuario (re-revisión de la vista
// única, M-1). Si otro usuario entra y su propia lectura falla, no se le enseña
// la página de quien estaba antes (guardado, lote y filas son por usuario).

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/data/api/album_page.dart';
import 'package:melora_client/data/api/external_page_repository.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/ui/error_state.dart';
import 'package:melora_client/ui/loading_state.dart';

import '../support/album_screen_harness.dart';
import '../support/fake_album_repository.dart';
import '../support/ytm_album_fixture.dart';

const String _browseId = 'MPREb_abc';
const String _ref = 'ytm:$_browseId';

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

/// Responde bien mientras [fails] sea falso y con un fallo después.
class _FlakyAlbumRepository extends FakeAlbumRepository {
  _FlakyAlbumRepository(super.pages);
  bool fails = false;

  /// Si es cierto, la lectura lanza (un defecto, no un fallo esperado).
  bool throws = false;

  /// Si no es nulo, la lectura espera a que se complete.
  Completer<void>? gate;

  @override
  Future<ExternalPageResult<AlbumPage>> page({
    required String baseUrl,
    required String ref,
  }) async {
    await gate?.future;
    if (throws) {
      throw StateError('respuesta inesperada');
    }
    return fails
        ? const ExternalPageFailure<AlbumPage>(ExternalPageError.network)
        : super.page(baseUrl: baseUrl, ref: ref);
  }
}

Future<void> _settle(WidgetTester tester) async {
  for (int i = 0; i < 10; i++) {
    await tester.pump(const Duration(milliseconds: 100));
  }
}

void main() {
  testWidgets('otro usuario cuya lectura falla no ve la página del anterior', (
    tester,
  ) async {
    final FakeAlbumRepository source = fakeYtmAlbum(
      browseId: _browseId,
      items: <Map<String, dynamic>>[],
    );
    final _FlakyAlbumRepository albums = _FlakyAlbumRepository(source.pages);
    final ProviderContainer container = await pumpAlbumScreen(
      tester,
      shell: MeloraShell.mobile,
      albums: albums,
      albumRef: _ref,
    );
    final SessionController session = container.read(
      sessionControllerProvider.notifier,
    );
    session.state = session.state.copyWith(user: _user('a'));
    await _settle(tester);
    expect(find.text('Live Album'), findsWidgets);

    albums.fails = true;
    session.state = session.state.copyWith(user: _user('b'));
    await _settle(tester);

    expect(find.byType(ErrorState), findsOneWidget);
    expect(find.text('Live Album'), findsNothing);
  });

  testWidgets(
    'mientras carga la lectura de otro usuario no se ve la del anterior',
    (tester) async {
      final FakeAlbumRepository source = fakeYtmAlbum(
        browseId: _browseId,
        items: <Map<String, dynamic>>[],
      );
      final _FlakyAlbumRepository albums = _FlakyAlbumRepository(source.pages);
      final ProviderContainer container = await pumpAlbumScreen(
        tester,
        shell: MeloraShell.mobile,
        albums: albums,
        albumRef: _ref,
      );
      final SessionController session = container.read(
        sessionControllerProvider.notifier,
      );
      session.state = session.state.copyWith(user: _user('a'));
      await _settle(tester);
      expect(find.text('Live Album'), findsWidgets);

      final Completer<void> gate = Completer<void>();
      albums.gate = gate;
      session.state = session.state.copyWith(user: _user('b'));
      await _settle(tester);

      expect(find.byType(LoadingState), findsOneWidget);
      expect(find.text('Live Album'), findsNothing);

      gate.complete();
      await _settle(tester);

      expect(find.text('Live Album'), findsWidgets);
    },
  );

  testWidgets('otro usuario cuya lectura lanza no ve la página del anterior', (
    tester,
  ) async {
    final FakeAlbumRepository source = fakeYtmAlbum(
      browseId: _browseId,
      items: <Map<String, dynamic>>[],
    );
    final _FlakyAlbumRepository albums = _FlakyAlbumRepository(source.pages);
    final ProviderContainer container = await pumpAlbumScreen(
      tester,
      shell: MeloraShell.mobile,
      albums: albums,
      albumRef: _ref,
    );
    final SessionController session = container.read(
      sessionControllerProvider.notifier,
    );
    session.state = session.state.copyWith(user: _user('a'));
    await _settle(tester);
    expect(find.text('Live Album'), findsWidgets);

    albums.throws = true;
    session.state = session.state.copyWith(user: _user('b'));
    await _settle(tester);

    expect(find.byType(ErrorState), findsOneWidget);
    expect(find.text('Live Album'), findsNothing);
  });
}
