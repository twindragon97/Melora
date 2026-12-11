// Sección «Administration» de la barra lateral de
// escritorio. Se decide por `permissions[]`, no por el rol: el usuario de las
// pruebas es siempre `Role.owner` y lo único que cambia es el conjunto.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/app_colors.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/playlists_repository.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/features/shell/desktop_sidebar.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/nav_icon.dart';

import '../support/fake_playlists_repository.dart';
import '../support/quiet_downloads_sync.dart';

class _Session extends SessionController {
  _Session(this.permissions);

  final Set<Permission> permissions;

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
    user: User(
      id: 'u-joel',
      username: 'joel',
      displayName: 'Joel',
      email: 'joel@melora.test',
      role: Role.owner,
      permissions: permissions,
      avatarArtworkId: null,
      memberSince: DateTime.utc(2026),
      trackCount: 0,
    ),
    permissions: permissions,
    rememberDevice: false,
    activeSessions: const [],
  );

  @override
  Future<void> refreshActiveSessions() async {}
}

const Set<Permission> _listener = <Permission>{
  Permission.libraryRead,
  Permission.playbackUse,
  Permission.downloadsRequest,
};

const Set<Permission> _admin = <Permission>{
  ..._listener,
  Permission.usersRead,
  Permission.downloadsQueueRead,
  Permission.auditRead,
};

Future<GoRouter> _pump(
  WidgetTester tester,
  Set<Permission> permissions, {
  String location = '/',
  bool compact = false,
  Size size = const Size(1440, 1000),
}) async {
  tester.view.physicalSize = size;
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);

  final GoRouter router = GoRouter(
    initialLocation: location,
    routes: <RouteBase>[
      GoRoute(
        path: '/:page(.*)',
        builder: (BuildContext context, GoRouterState state) => Scaffold(
          body: Row(
            children: <Widget>[
              DesktopSidebar(location: state.uri.path, compact: compact),
              const Expanded(child: SizedBox()),
            ],
          ),
        ),
      ),
    ],
  );
  addTearDown(router.dispose);

  final ProviderContainer container = ProviderContainer(
    overrides: [
      ...quietDownloadsSync,
      platformOverrideProvider.overrideWithValue(MeloraShell.desktop),
      playbackSchedulerProvider.overrideWithValue((_, _) {}),
      toastSchedulerProvider.overrideWithValue((_, _) {}),
      playlistsRepositoryProvider.overrideWithValue(FakePlaylistsRepository()),
      sessionControllerProvider.overrideWith(() => _Session(permissions)),
    ],
  );
  addTearDown(container.dispose);

  await tester.pumpWidget(
    UncontrolledProviderScope(
      container: container,
      child: MaterialApp.router(
        theme: MeloraTheme.desktop(),
        routerConfig: router,
      ),
    ),
  );
  await tester.pumpAndSettle();
  return router;
}

Color? _labelColor(WidgetTester tester, String label) =>
    tester.widget<Text>(find.text(label)).style?.color;

void main() {
  testWidgets('un Listener no ve la sección Administration', (tester) async {
    await _pump(tester, _listener);

    expect(find.text('ADMINISTRATION'), findsNothing);
    expect(find.text('Users and access'), findsNothing);
    expect(find.text('Download queue'), findsNothing);
    expect(find.text('Audit log'), findsNothing);
  });

  testWidgets('un Admin ve la sección con las tres entradas en orden', (
    tester,
  ) async {
    await _pump(tester, _admin);

    expect(find.text('ADMINISTRATION'), findsOneWidget);
    final double users = tester.getTopLeft(find.text('Users and access')).dy;
    final double queue = tester.getTopLeft(find.text('Download queue')).dy;
    final double audit = tester.getTopLeft(find.text('Audit log')).dy;
    expect(users, lessThan(queue));
    expect(queue, lessThan(audit));
  });

  testWidgets('cada entrada se muestra solo con su permiso', (tester) async {
    await _pump(tester, <Permission>{..._listener, Permission.auditRead});

    expect(find.text('ADMINISTRATION'), findsOneWidget);
    expect(find.text('Audit log'), findsOneWidget);
    expect(find.text('Users and access'), findsNothing);
    expect(find.text('Download queue'), findsNothing);
  });

  for (final (String label, String route) in <(String, String)>[
    ('Users and access', '/admin/users'),
    ('Download queue', '/admin/queue'),
    ('Audit log', '/admin/audit'),
  ]) {
    testWidgets('«$label» navega a $route', (tester) async {
      final GoRouter router = await _pump(tester, _admin);

      await tester.tap(find.text(label));
      await tester.pumpAndSettle();

      expect(router.routeInformationProvider.value.uri.path, route);
    });
  }

  for (final String location in <String>[
    '/admin/invitations',
    '/admin/users/u-ana',
  ]) {
    testWidgets('«Users and access» sigue activa en $location', (tester) async {
      await _pump(tester, _admin, location: location);

      expect(_labelColor(tester, 'Users and access'), AppColors.textPrimary);
      expect(_labelColor(tester, 'Download queue'), AppColors.textMuted);
    });
  }

  testWidgets('compacto: tres entradas con su etiqueta y sin cabecera', (
    tester,
  ) async {
    final SemanticsHandle semantics = tester.ensureSemantics();
    await _pump(tester, _admin, compact: true);

    expect(find.text('ADMINISTRATION'), findsNothing);
    for (final String label in <String>[
      'Users and access',
      'Download queue',
      'Audit log',
    ]) {
      expect(find.bySemanticsLabel(label), findsOneWidget);
    }
    semantics.dispose();
  });

  for (final bool compact in <bool>[false, true]) {
    testWidgets('cada entrada de administración pinta su icono '
        '(compacto: $compact)', (tester) async {
      await _pump(tester, <Permission>{
        ..._admin,
        Permission.serverStatusRead,
      }, compact: compact);

      final List<NavGlyph> glyphs = tester
          .widgetList<NavIcon>(find.byType(NavIcon))
          .map((NavIcon icon) => icon.glyph)
          .toList();
      for (final NavGlyph glyph in <NavGlyph>[
        NavGlyph.users,
        NavGlyph.downloadQueue,
        NavGlyph.auditLog,
        NavGlyph.server,
      ]) {
        expect(glyphs.where((NavGlyph g) => g == glyph), hasLength(1));
      }
    });
  }

  testWidgets('con permisos de admin y 500 px de alto no desborda', (
    tester,
  ) async {
    await _pump(tester, _admin, size: const Size(1440, 500));

    expect(tester.takeException(), isNull);
  });

  testWidgets('la entrada activa queda marcada y las demás no', (tester) async {
    await _pump(tester, _admin, location: '/admin/queue');

    // Activa `textPrimary`, el resto `textMuted`.
    expect(_labelColor(tester, 'Download queue'), AppColors.textPrimary);
    expect(_labelColor(tester, 'Users and access'), AppColors.textMuted);
    expect(_labelColor(tester, 'Audit log'), AppColors.textMuted);
  });
}
