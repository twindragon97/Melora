/// Volver de un álbum empujado encima recarga el álbum de abajo.
///
/// Estás viendo el álbum A. Una fila ofrece ir a otro álbum B -- un `push`, no
/// un `go`: A no se desecha, se queda montado debajo. El estado de detalle es
/// compartido por todas las pantallas de álbum, así que al volver atrás A
/// tiene que pedir su álbum otra vez (`RouteAware.didPopNext`, porque ni
/// `build` ni `didChangeDependencies` se repiten solos por volver a ser la
/// pantalla visible -- `ModalRoute` cachea su página y la reutiliza). M19 C8a
/// retiró el sondeo que antes se reclamaba aquí; la recarga se queda.
///
/// No hace falta `go_router` para reproducirlo: el mecanismo es
/// `RouteAware`/`RouteObserver`, independiente del router.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/routing/catalog_album_route_observer.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/catalog_repository.dart';
import 'package:melora_client/data/api/catalog_result.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/features/catalog/catalog_album_screen.dart';
import 'package:melora_client/state/session_controller.dart';

import '../support/fake_catalog_repository.dart';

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

/// Sustituye a `tester.pumpAndSettle()` en esta prueba. `CatalogAlbumScreen`
/// pasa brevemente por `CatalogDetailLoadingView`, que dibuja `LoadingState`
/// (`ui/loading_state.dart`): su `AnimationController` corre con
/// `..repeat(reverse: true)`, sin fin, a propósito (es el pulso del
/// esqueleto). Mientras esa animación siga viva, `pumpAndSettle` nunca se
/// asienta, así que un puñado de `pump` acotados basta para que la transición
/// de página (300 ms) y el `Future` del repositorio falso terminen.
Future<void> _settle(WidgetTester tester) async {
  for (int i = 0; i < 10; i++) {
    await tester.pump(const Duration(milliseconds: 100));
  }
}

void main() {
  testWidgets(
    'volver de un álbum empujado encima recarga el álbum de abajo',
    (WidgetTester tester) async {
      int albumACalls = 0;

      await tester.pumpWidget(
        ProviderScope(
          overrides: [
            platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
            sessionControllerProvider.overrideWith(_SessionWithServer.new),
            catalogRepositoryProvider.overrideWithValue(
              FakeCatalogRepository(
                getAlbumHandler:
                    ({required String baseUrl, required String albumId}) async {
                      if (albumId == 'album-A') {
                        albumACalls++;
                        return AlbumDetailSuccess(
                          buildAlbumDetailResponse(
                            id: 'album-A',
                            availability: Availability.queued,
                          ),
                        );
                      }
                      return AlbumDetailSuccess(
                        buildAlbumDetailResponse(
                          id: 'album-B',
                          availability: Availability.notAvailable,
                        ),
                      );
                    },
              ),
            ),
          ],
          child: MaterialApp(
            theme: MeloraTheme.mobile(),
            navigatorObservers: <NavigatorObserver>[catalogAlbumRouteObserver],
            home: const CatalogAlbumScreen(albumId: 'album-A'),
          ),
        ),
      );
      await _settle(tester);
      expect(albumACalls, 1, reason: 'carga inicial de A');

      // "Go to album" -> empuja B encima de A. Con `push`, A no se desecha:
      // sigue montado debajo.
      final BuildContext albumAContext = tester.element(
        find.byType(CatalogAlbumScreen),
      );
      Navigator.of(albumAContext).push(
        MaterialPageRoute<void>(
          builder: (_) => const CatalogAlbumScreen(albumId: 'album-B'),
        ),
      );
      await _settle(tester);

      expect(
        // `find.byType` se salta por defecto lo `Offstage` -- y A, tapada
        // por B, vive exactamente ahí.
        find.byType(CatalogAlbumScreen, skipOffstage: false),
        findsNWidgets(2),
        reason: 'A sigue vivo debajo de B -- un `push`, no un `go`',
      );

      // Vuelve atrás: B se desecha del todo y A vuelve a ser la pantalla
      // visible.
      Navigator.of(tester.element(find.byType(CatalogAlbumScreen).last)).pop();
      await _settle(tester);

      expect(
        find.byType(CatalogAlbumScreen),
        findsOneWidget,
        reason: 'B ya se desechó del todo',
      );
      expect(
        albumACalls,
        greaterThan(1),
        reason: 'A debe volver a pedir su álbum al reaparecer',
      );
    },
  );
}
