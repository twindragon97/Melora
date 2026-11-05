import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/routing/routes.dart';

void main() {
  const String uuid = '3f2b8c1e-9d4a-4e7b-8a61-0c5d2f9e7b10';

  test('un uuid queda igual en playlist y mix', () {
    expect(Routes.playlist(uuid), '/playlist/$uuid');
    expect(Routes.mix(uuid), '/mix/$uuid');
  });

  test('un id con / no añade segmentos a la ruta', () {
    expect(Routes.playlist('abc/edit'), '/playlist/abc%2Fedit');
    expect(Routes.mix('abc/edit'), '/mix/abc%2Fedit');
  });

  for (final (String name, String Function(String) build, String prefix)
      in <(String, String Function(String), String)>[
        ('playlist', Routes.playlist, 'detalle'),
        ('mix', Routes.mix, 'mix'),
      ]) {
    testWidgets('$name: id con / llega entero a la pantalla de detalle', (
      WidgetTester tester,
    ) async {
      final GoRouter router = GoRouter(
        initialLocation: '/start',
        routes: <RouteBase>[
          GoRoute(path: '/start', builder: (_, _) => const Text('inicio')),
          GoRoute(
            path: Routes.playlistPattern,
            builder: (_, GoRouterState s) =>
                Text('detalle ${s.pathParameters['id']}'),
          ),
          GoRoute(
            path: Routes.playlistEditPattern,
            builder: (_, GoRouterState s) =>
                Text('edicion ${s.pathParameters['id']}'),
          ),
          GoRoute(
            path: Routes.mixPattern,
            builder: (_, GoRouterState s) =>
                Text('mix ${s.pathParameters['id']}'),
          ),
        ],
      );
      addTearDown(router.dispose);
      await tester.pumpWidget(MaterialApp.router(routerConfig: router));

      router.go(build('abc/edit'));
      await tester.pumpAndSettle();

      expect(find.text('$prefix abc/edit'), findsOneWidget);
      expect(find.textContaining('edicion'), findsNothing);
    });
  }
}
