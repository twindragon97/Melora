/// Volver de un álbum empujado encima recarga el álbum de abajo.
///
/// Estás viendo el álbum A. Una fila ofrece ir a otro álbum B -- un `push`, no
/// un `go`: A no se desecha, se queda montado debajo. Al volver atrás A tiene
/// que pedir su álbum otra vez (`RouteAware.didPopNext`, porque ni `build` ni
/// `didChangeDependencies` se repiten solos por volver a ser la pantalla
/// visible -- `ModalRoute` cachea su página y la reutiliza).
///
/// No hace falta `go_router` para reproducirlo: el mecanismo es
/// `RouteAware`/`RouteObserver`, y `AlbumScreen` busca el observador del
/// `Navigator` donde vive (`albumRouteObserverFor`).
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/routing/album_route_observer.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/album_page.dart';
import 'package:melora_client/data/api/album_repository.dart';
import 'package:melora_client/data/api/external_page_repository.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/features/album/album_screen.dart';
import 'package:melora_client/state/session_controller.dart';

import '../support/album_page_json.dart';
import '../support/fake_album_repository.dart';

class _SessionWithServer extends SessionController {
  @override
  SessionState build() {
    return const SessionState.initial().copyWith(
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
    );
  }
}

ExternalPageResult<AlbumPage> _page(String ref) => ExternalPageSuccess<AlbumPage>(
  AlbumPage.fromJson(
    albumPageJson(canonicalRef: ref, albumId: ref, title: 'Album $ref'),
  ),
);

/// Sustituye a `pumpAndSettle`: el esqueleto de carga anima sin fin.
Future<void> _settle(WidgetTester tester) async {
  for (int i = 0; i < 10; i++) {
    await tester.pump(const Duration(milliseconds: 100));
  }
}

Widget _app(FakeAlbumRepository albums, List<NavigatorObserver> observers) =>
    ProviderScope(
      overrides: [
        platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
        sessionControllerProvider.overrideWith(_SessionWithServer.new),
        albumRepositoryProvider.overrideWithValue(albums),
      ],
      child: MaterialApp(
        theme: MeloraTheme.mobile(),
        navigatorObservers: observers,
        home: const AlbumScreen(albumRef: 'album-A'),
      ),
    );

void main() {
  testWidgets('volver de un álbum empujado encima recarga el álbum de abajo', (
    WidgetTester tester,
  ) async {
    final FakeAlbumRepository albums = FakeAlbumRepository(
      <String, ExternalPageResult<AlbumPage>>{
        'album-A': _page('album-A'),
        'album-B': _page('album-B'),
      },
    );
    await tester.pumpWidget(
      _app(albums, <NavigatorObserver>[albumRouteObservers.first]),
    );
    await _settle(tester);
    expect(albums.calls.where((String r) => r == 'album-A').length, 1);

    Navigator.of(tester.element(find.byType(AlbumScreen))).push(
      MaterialPageRoute<void>(
        builder: (_) => const AlbumScreen(albumRef: 'album-B'),
      ),
    );
    await _settle(tester);
    expect(
      find.byType(AlbumScreen, skipOffstage: false),
      findsNWidgets(2),
      reason: 'A sigue vivo debajo de B -- un `push`, no un `go`',
    );

    Navigator.of(tester.element(find.byType(AlbumScreen).last)).pop();
    await _settle(tester);

    expect(find.byType(AlbumScreen), findsOneWidget);
    expect(
      albums.calls.where((String r) => r == 'album-A').length,
      greaterThan(1),
      reason: 'A debe volver a pedir su álbum al reaparecer',
    );
  });

  testWidgets('sin observador en su pila, volver no recarga (no revienta)', (
    WidgetTester tester,
  ) async {
    final FakeAlbumRepository albums = FakeAlbumRepository(
      <String, ExternalPageResult<AlbumPage>>{
        'album-A': _page('album-A'),
        'album-B': _page('album-B'),
      },
    );
    await tester.pumpWidget(_app(albums, const <NavigatorObserver>[]));
    await _settle(tester);
    Navigator.of(tester.element(find.byType(AlbumScreen))).push(
      MaterialPageRoute<void>(
        builder: (_) => const AlbumScreen(albumRef: 'album-B'),
      ),
    );
    await _settle(tester);
    Navigator.of(tester.element(find.byType(AlbumScreen).last)).pop();
    await _settle(tester);
    expect(tester.takeException(), isNull);
  });
}
