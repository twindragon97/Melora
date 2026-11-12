// M24b C7 (D-360.1): entrada «Server» de la barra lateral de escritorio, hub
// D02 con los subtítulos reales y miga «Server ›» en las páginas hijas. Los
// cuerpos pasan por el Dio y los parsers reales; solo la red es un adaptador.

import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/auth_repository.dart'
    show sessionDioProvider;
import 'package:melora_client/data/api/playlists_repository.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/features/admin/admin_screen.dart';
import 'package:melora_client/features/shell/desktop_sidebar.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_playlists_repository.dart';
import '../support/quiet_downloads_sync.dart';

const int _freeBytes = 820 * 1000 * 1000 * 1000;
const int _totalBytes = 2000 * 1000 * 1000 * 1000;

const Set<Permission> _basics = <Permission>{
  Permission.libraryRead,
  Permission.playbackUse,
};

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

class _Adapter implements HttpClientAdapter {
  _Adapter({required this.storageWorks, this.journalAlarm = false});

  final bool storageWorks;
  final bool journalAlarm;

  @override
  void close({bool force = false}) {}

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    final String path = options.uri.path;
    if (path == '/api/v1/admin/status/storage' && storageWorks) {
      return _json(<String, Object?>{
        'free_bytes': _freeBytes,
        'total_bytes': _totalBytes,
      });
    }
    if (path == '/api/v1/admin/providers') {
      return _json(<String, Object?>{
        'providers': <Map<String, Object?>>[
          <String, Object?>{
            'id': 'youtube_music',
            'configuration': 'not_required',
            'last_failure': null,
            'last_success_at': null,
          },
          <String, Object?>{
            'id': 'spotify_import',
            'configuration': 'not_required',
            'last_failure': null,
            'last_success_at': null,
          },
          <String, Object?>{
            'id': 'lastfm',
            'configuration': 'configured',
            'gate': <String, Object?>{
              'stop_reason': null,
              'stopped_at': null,
              'rate_limited_until': null,
            },
            'links_needing_reconnect': 0,
          },
        ],
      });
    }
    if (path == '/api/v1/admin/settings/audit-retention') {
      return _json(<String, Object?>{'retention_days': 365});
    }
    if (path == '/api/v1/admin/status/security-journal') {
      return _json(<String, Object?>{
        'alarm': journalAlarm,
        'pending_lines': journalAlarm ? 14 : 0,
        'oldest_pending_age_seconds': journalAlarm ? 10800 : null,
        'is_writable': true,
      });
    }
    return _json(<String, Object?>{'code': 'unavailable'}, 503);
  }
}

ResponseBody _json(Object body, [int status = 200]) => ResponseBody.fromString(
  jsonEncode(body),
  status,
  headers: <String, List<String>>{
    Headers.contentTypeHeader: <String>[
      status >= 400 ? 'application/problem+json' : 'application/json',
    ],
  },
);

Future<GoRouter> _pump(
  WidgetTester tester,
  Set<Permission> permissions, {
  String location = '/',
  bool storageWorks = true,
  bool journalAlarm = false,
}) async {
  tester.view.physicalSize = const Size(1440, 1000);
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
              DesktopSidebar(location: state.uri.path, compact: false),
              Expanded(
                child: state.uri.path.startsWith('/admin/')
                    ? AdminScreen(section: state.uri.pathSegments.last)
                    : const SizedBox(),
              ),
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
      sessionDioProvider.overrideWithValue(
        Dio()
          ..httpClientAdapter = _Adapter(
            storageWorks: storageWorks,
            journalAlarm: journalAlarm,
          ),
      ),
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

Finder _sidebarServer() => find.descendant(
  of: find.byType(DesktopSidebar),
  matching: find.text(AppStrings.adminServerTitle),
);

String _path(GoRouter router) => router.routeInformationProvider.value.uri.path;

void main() {
  const Set<Permission> statusOnly = <Permission>{
    ..._basics,
    Permission.serverStatusRead,
  };
  const Set<Permission> settingsOnly = <Permission>{
    ..._basics,
    Permission.serverSettingsRead,
  };
  const Set<Permission> both = <Permission>{
    ..._basics,
    Permission.serverStatusRead,
    Permission.serverSettingsRead,
  };

  group('barra lateral', () {
    testWidgets('«Server» no aparece sin permisos de servidor', (tester) async {
      await _pump(tester, <Permission>{..._basics, Permission.auditRead});

      expect(_sidebarServer(), findsNothing);
    });

    for (final (String name, Set<Permission> permissions)
        in <(String, Set<Permission>)>[
          ('server.status.read', statusOnly),
          ('server.settings.read', settingsOnly),
        ]) {
      testWidgets('«Server» aparece con solo $name, tras «Audit log»', (
        tester,
      ) async {
        await _pump(tester, <Permission>{...permissions, Permission.auditRead});

        expect(_sidebarServer(), findsOneWidget);
        expect(
          tester.getTopLeft(_sidebarServer()).dy,
          greaterThan(tester.getTopLeft(find.text('Audit log')).dy),
        );
      });
    }

    testWidgets('tocar «Server» abre el hub', (tester) async {
      final GoRouter router = await _pump(tester, both);

      await tester.tap(_sidebarServer());
      await tester.pumpAndSettle();

      expect(_path(router), '/admin/server');
      expect(find.text(AppStrings.adminServerLead), findsOneWidget);
    });
  });

  group('hub', () {
    testWidgets('pinta las tres filas con sus subtítulos reales', (
      tester,
    ) async {
      await _pump(tester, both, location: '/admin/server');

      expect(find.text(AppStrings.adminStorageTitle), findsOneWidget);
      expect(find.text(AppStrings.adminProvidersTitle), findsOneWidget);
      expect(find.text(AppStrings.settingsTitle), findsOneWidget);
      expect(
        find.text(AppStrings.adminStorageSub(_freeBytes, _totalBytes)),
        findsOneWidget,
      );
      expect(find.text(AppStrings.settingsEntrySub(365)), findsOneWidget);
    });

    testWidgets('D02b: con la alarma del diario, la fila muestra la retención '
        'y además el aviso', (tester) async {
      await _pump(tester, both, location: '/admin/server', journalAlarm: true);

      expect(find.text(AppStrings.settingsEntrySub(365)), findsOneWidget);
      expect(find.text(AppStrings.settingsEntryAttention), findsOneWidget);
      expect(find.byIcon(Icons.warning_amber_rounded), findsOneWidget);
    });

    testWidgets('un subtítulo que falla pinta «—» y la fila sigue pulsable', (
      tester,
    ) async {
      final GoRouter router = await _pump(
        tester,
        both,
        location: '/admin/server',
        storageWorks: false,
      );

      expect(find.text(AppStrings.adminStorageSubUnknown), findsOneWidget);
      // El resto de filas no se ve afectado.
      expect(find.text(AppStrings.providersAllWorking), findsOneWidget);
      expect(find.text(AppStrings.settingsEntrySub(365)), findsOneWidget);

      await tester.tap(find.text(AppStrings.adminStorageTitle));
      await tester.pumpAndSettle();
      expect(_path(router), '/admin/storage');
    });

    testWidgets('cada fila se ve con su permiso', (tester) async {
      await _pump(tester, settingsOnly, location: '/admin/server');

      expect(find.text(AppStrings.settingsTitle), findsOneWidget);
      expect(find.text(AppStrings.adminStorageTitle), findsNothing);
      expect(find.text(AppStrings.adminProvidersTitle), findsNothing);
    });

    for (final (String row, String route) in <(String, String)>[
      (AppStrings.adminStorageTitle, '/admin/storage'),
      (AppStrings.adminProvidersTitle, '/admin/providers'),
      (AppStrings.settingsTitle, '/admin/settings'),
    ]) {
      testWidgets('«$row» navega a $route y la página lleva «Server ›»', (
        tester,
      ) async {
        final GoRouter router = await _pump(
          tester,
          both,
          location: '/admin/server',
        );
        expect(find.text(AppStrings.adminServerBreadcrumb), findsNothing);

        await tester.tap(find.text(row));
        await tester.pumpAndSettle();

        expect(_path(router), route);
        expect(find.text(AppStrings.adminServerBreadcrumb), findsOneWidget);

        await tester.tap(find.text(AppStrings.adminServerBreadcrumb));
        await tester.pumpAndSettle();
        expect(_path(router), '/admin/server');
      });
    }
  });
}
