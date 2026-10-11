/// ADR-0009 §1, defecto "Queued eterno" medido por el owner esta tarde:
/// `CatalogAlbumScreen.dispose()` ponía a `null`, sin condición, el álbum
/// que `ServerCatalogController` debía seguir sondeando.
///
/// El camino real: estás viendo el álbum A, con una fila `queued`, así que
/// el sondeo está vivo sobre A. Una fila ofrece ir a otro álbum B -- un
/// `push`, no un `go`: A no se desecha, se queda montado debajo. Vuelves
/// atrás: B se desecha de verdad (con retraso, al terminar su animación de
/// salida) y pone el objetivo de sondeo a `null` sin mirar si seguía
/// siendo el suyo. A sigue vivo y con la fila viva, pero nadie reclamó el
/// objetivo por él: "Queued" se queda eterno hasta salir y volver a entrar
/// a A.
///
/// El arreglo tiene dos mitades, y esta prueba solo pasa con las dos
/// puestas:
/// - A tiene que reclamar el objetivo **al reaparecer**, no solo en su
///   propio `initState`/`didUpdateWidget` (`RouteAware.didPopNext`, porque
///   ni `build` ni `didChangeDependencies` se repiten solos por volver a
///   ser la pantalla visible -- `ModalRoute` cachea su página y la
///   reutiliza).
/// - El `dispose()` de B tiene que comprobar que el objetivo **sigue
///   siendo el suyo** antes de borrarlo, porque `didPopNext` de A se
///   dispara *antes* de que el `dispose()` de B llegue a ejecutarse (es
///   asíncrono, al terminar la transición de salida): sin esa guarda, el
///   `dispose` tardío de B pisaría con `null` lo que A ya había reclamado.
///
/// No hace falta `go_router` para reproducirlo: el mecanismo que falla es
/// `RouteAware`/`RouteObserver`, que es independiente del router y
/// funciona igual con un `Navigator` directo.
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
import 'package:melora_client/state/server_catalog_controller.dart';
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

/// Planificador manual del sondeo (ADR-0009 §1): mismo patrón que el de
/// `test/state/server_catalog_controller_test.dart`, duplicado a propósito
/// -- es una clase de apoyo privada de ese archivo, no algo compartido en
/// `test/support/`.
class _ManualAlbumPollScheduler {
  final List<void Function()> _pending = <void Function()>[];

  void call(Duration delay, void Function() onElapsed) {
    _pending.add(onElapsed);
  }

  bool get isEmpty => _pending.isEmpty;

  // Recibe el `tester` y usa `pump`, no `pumpEventQueue` (al revés que la
  // clase gemela de `server_catalog_controller_test.dart`, que vive en una
  // prueba `test()` normal sin `TestWidgetsFlutterBinding` de por medio):
  // en una `testWidgets`, el reloj lo controla el binding de pruebas, y
  // `pumpEventQueue` espera turnos del *event loop real* que ese binding
  // no concede sola -- se queda colgada para siempre en vez de fallar.
  Future<void> fireOldest(WidgetTester tester) async {
    final void Function() callback = _pending.removeAt(0);
    callback();
    await tester.pump();
  }
}

/// Sustituye a `tester.pumpAndSettle()` en esta prueba. `CatalogAlbumScreen`
/// pasa brevemente por `CatalogDetailLoadingView`, que dibuja `LoadingState`
/// (`ui/loading_state.dart`): su `AnimationController` corre con
/// `..repeat(reverse: true)`, sin fin, a propósito (es el pulso del
/// esqueleto). Mientras esa animación siga viva, `pumpAndSettle` nunca ve
/// "cero frames programados" y no se asienta -- cuelga hasta su propio tope
/// de 10 minutos, exactamente lo que le pasó a la primera versión de esta
/// prueba. Mismo motivo por el que `download_result_syncs_catalog_row_test
/// .dart` tuvo que sustituir `toastSchedulerProvider` por uno mudo: aquí no
/// hay forma de inyectar un planificador (es una animación de UI, no un
/// `Timer` detrás de un provider), así que la solución es no pedirle a
/// Flutter que espere a que *todo* se quede quieto -- un puñado de `pump`
/// acotados basta de sobra para que la transición de página (300 ms) y el
/// `Future` del repositorio falso (que resuelve en el siguiente microtask,
/// sin esperas reales) terminen.
Future<void> _settle(WidgetTester tester) async {
  for (int i = 0; i < 10; i++) {
    await tester.pump(const Duration(milliseconds: 100));
  }
}

void main() {
  testWidgets(
    'volver de un álbum empujado encima reactiva el sondeo del álbum de '
    'abajo, y un paused huérfano no lo deja muerto',
    (WidgetTester tester) async {
      final _ManualAlbumPollScheduler scheduler = _ManualAlbumPollScheduler();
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
                        // Siempre `queued`: lo que se comprueba es si se
                        // vuelve a consultar, no que la descarga termine.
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
            albumPollSchedulerProvider.overrideWithValue(scheduler.call),
          ],
          child: MaterialApp(
            theme: MeloraTheme.mobile(),
            navigatorObservers: <NavigatorObserver>[catalogAlbumRouteObserver],
            home: const CatalogAlbumScreen(albumId: 'album-A'),
          ),
        ),
      );
      await _settle(tester);

      final ProviderContainer container = ProviderScope.containerOf(
        tester.element(find.byType(CatalogAlbumScreen)),
      );
      final ServerCatalogController controller = container.read(
        serverCatalogControllerProvider.notifier,
      );

      expect(albumACalls, 1, reason: 'carga inicial de A');
      expect(
        scheduler.isEmpty,
        isFalse,
        reason: 'A tiene una fila queued: debe quedar un tick programado',
      );

      // Un `paused` huérfano previo (p. ej. una pantalla anterior que se
      // desechó sin que le llegara el `resumed` que lo habría limpiado):
      // tiene que ser el estado de partida más hostil posible para lo que
      // sigue, no el más cómodo.
      controller.pauseAlbumPolling();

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
        // por B, vive exactamente ahí -- así que hay que pedirle
        // explícitamente que no lo haga para contar las dos.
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
        controller.polledAlbumId,
        'album-A',
        reason:
            'A sigue vivo y con una fila queued: tiene que volver a ser el '
            'objetivo de sondeo, no quedarse en null para siempre',
      );
      expect(
        scheduler.isEmpty,
        isFalse,
        reason:
            'reclamar el objetivo no basta: tiene que haber un tick '
            'programado de verdad, o "Queued" se queda eterno aunque el '
            'objetivo diga A',
      );

      await scheduler.fireOldest(tester);
      expect(
        albumACalls,
        greaterThan(1),
        reason: 'el sondeo de A debe haber vuelto a consultar al servidor',
      );
    },
  );
}
