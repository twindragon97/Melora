// M24b R2c: las filas Storage, Providers y Server settings salen de una sola
// definición (permiso, orden) en la tarjeta móvil, en `_AdminGroup` y en el
// hub; `AdminScreen` aplica el mismo permiso a la ruta. Más la accesibilidad
// del reintento de la tarjeta del servidor y del campo de días en móvil.

import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter/semantics.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/auth_repository.dart'
    show sessionDioProvider;
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/data/api/server_stats_repository.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/features/admin/admin_screen.dart';
import 'package:melora_client/features/profile/profile_screen.dart';
import 'package:melora_client/features/settings/desktop_settings_screen.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/restricted_state.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_library_saves_repository.dart';
import '../support/fake_record_store.dart';

const Set<Permission> _statusOnly = <Permission>{Permission.serverStatusRead};
const Set<Permission> _settingsOnly = <Permission>{
  Permission.serverSettingsRead,
};
const Set<Permission> _both = <Permission>{
  Permission.serverStatusRead,
  Permission.serverSettingsRead,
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
      role: Role.admin,
      permissions: permissions,
      avatarArtworkId: null,
      memberSince: DateTime.utc(2026),
      trackCount: 0,
    ),
    permissions: permissions,
    rememberDevice: false,
    activeSessions: const <Session>[],
  );

  @override
  Future<void> refreshActiveSessions() async {}
}

/// Todo responde 503: los subtítulos caen a «—» y no importa qué se pida.
class _UnavailableAdapter implements HttpClientAdapter {
  @override
  void close({bool force = false}) {}

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async => ResponseBody.fromString(
    jsonEncode(<String, Object?>{'code': 'unavailable'}),
    503,
    headers: <String, List<String>>{
      Headers.contentTypeHeader: <String>['application/problem+json'],
    },
  );
}

class _FailingStats implements ServerStatsRepository {
  @override
  Future<ServerStatsResult> fetchStats({required String baseUrl}) async =>
      const ServerStatsFailure();
}

Future<void> _pump(
  WidgetTester tester,
  Set<Permission> permissions,
  Widget home, {
  required MeloraShell shell,
}) async {
  tester.view.physicalSize = shell == MeloraShell.mobile
      ? const Size(412, 3000)
      : const Size(1440, 2000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final List<Override> overrides = <Override>[
    platformOverrideProvider.overrideWithValue(shell),
    sessionControllerProvider.overrideWith(() => _Session(permissions)),
    sessionDioProvider.overrideWithValue(
      Dio()..httpClientAdapter = _UnavailableAdapter(),
    ),
    playbackSchedulerProvider.overrideWithValue((_, _) {}),
    toastSchedulerProvider.overrideWithValue((_, _) {}),
    librarySavesRepositoryProvider.overrideWithValue(
      FakeLibrarySavesRepository(),
    ),
    listenOutboxStoreProvider.overrideWithValue(FakeRecordStore()),
    serverStatsRepositoryProvider.overrideWithValue(_FailingStats()),
  ];
  await tester.pumpWidget(
    ProviderScope(
      overrides: overrides,
      child: MaterialApp(
        theme: shell == MeloraShell.mobile
            ? MeloraTheme.mobile()
            : MeloraTheme.desktop(),
        home: home,
      ),
    ),
  );
  await tester.pumpAndSettle();
}

/// Las tres surfaces, con el título con el que cada una pinta Providers.
final List<
  ({
    String name,
    MeloraShell shell,
    Widget home,
    String providersTitle,
  })
>
_surfaces = <({String name, MeloraShell shell, Widget home, String providersTitle})>[
  (
    name: 'tarjeta del perfil móvil',
    shell: MeloraShell.mobile,
    home: const ProfileScreen(),
    providersTitle: AppStrings.adminProvidersTitle,
  ),
  (
    name: 'grupo de Ajustes de escritorio',
    shell: MeloraShell.desktop,
    home: const DesktopSettingsScreen(),
    providersTitle: AppStrings.adminProvidersTitle,
  ),
  (
    name: 'hub de escritorio',
    shell: MeloraShell.desktop,
    home: const AdminScreen(section: 'server'),
    providersTitle: AppStrings.adminProvidersTitle,
  ),
];

void main() {
  for (final surface in _surfaces) {
    group(surface.name, () {
      testWidgets('con solo server.settings.read no hay Storage ni Providers', (
        tester,
      ) async {
        await _pump(tester, _settingsOnly, surface.home, shell: surface.shell);

        expect(find.text(AppStrings.settingsTitle), findsOneWidget);
        expect(find.text(AppStrings.adminStorageTitle), findsNothing);
        expect(find.text(surface.providersTitle), findsNothing);
      });

      testWidgets('con solo server.status.read no hay Server settings', (
        tester,
      ) async {
        await _pump(tester, _statusOnly, surface.home, shell: surface.shell);

        expect(find.text(AppStrings.adminStorageTitle), findsOneWidget);
        expect(find.text(surface.providersTitle), findsOneWidget);
        expect(find.text(AppStrings.settingsTitle), findsNothing);
      });

      testWidgets('el orden es Storage, Providers, Server settings', (
        tester,
      ) async {
        await _pump(tester, _both, surface.home, shell: surface.shell);

        final double storage = tester
            .getTopLeft(find.text(AppStrings.adminStorageTitle))
            .dy;
        final double providers = tester
            .getTopLeft(find.text(surface.providersTitle))
            .dy;
        final double settings = tester
            .getTopLeft(find.text(AppStrings.settingsTitle))
            .dy;
        expect(storage, lessThan(providers));
        expect(providers, lessThan(settings));
      });
    });
  }

  group('ruta de AdminScreen', () {
    for (final (String section, Set<Permission> denied) in <(String, Set<Permission>)>[
      ('storage', _settingsOnly),
      ('providers', _settingsOnly),
      ('settings', _statusOnly),
    ]) {
      testWidgets('/admin/$section no se abre sin su permiso', (tester) async {
        await _pump(
          tester,
          denied,
          AdminScreen(section: section),
          shell: MeloraShell.desktop,
        );

        expect(find.byType(RestrictedState), findsOneWidget);
      });
    }

    testWidgets('el hub se abre con cualquiera de los dos permisos', (
      tester,
    ) async {
      for (final Set<Permission> permissions in <Set<Permission>>[
        _statusOnly,
        _settingsOnly,
      ]) {
        await _pump(
          tester,
          permissions,
          const AdminScreen(section: 'server'),
          shell: MeloraShell.desktop,
        );
        expect(find.byType(RestrictedState), findsNothing);
      }
    });
  });

  testWidgets('el error de la tarjeta del servidor es un botón con su texto', (
    tester,
  ) async {
    await _pump(
      tester,
      _statusOnly,
      const ProfileScreen(),
      shell: MeloraShell.mobile,
    );

    final SemanticsNode node = tester.getSemantics(
      find.bySemanticsLabel(RegExp(AppStrings.serverCardRetryMobile)).first,
    );
    expect(node.flagsCollection.isButton, isTrue);
  });
}
