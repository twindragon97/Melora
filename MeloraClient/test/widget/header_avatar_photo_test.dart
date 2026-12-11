// El avatar de Home (móvil) y el de la barra de título (escritorio) enseñan la
// foto subida por el usuario y, sin foto, la inicial sobre el degradado.
library;

import 'dart:convert';
import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/bootstrap_response.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/features/home/home_screen.dart';
import 'package:melora_client/features/shell/desktop_title_bar.dart';
import 'package:melora_client/state/external_download_controller.dart';
import 'package:melora_client/state/own_avatar.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/recently_played_controller.dart';
import 'package:melora_client/state/session_controller.dart';

final Uint8List _png = base64Decode(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA'
  '60e6kgAAAABJRU5ErkJggg==',
);

class _FakeRecentlyPlayedController extends RecentlyPlayedController {
  @override
  RecentlyPlayedState build() => const RecentlyPlayedState();

  @override
  Future<void> refresh() async {}
}

class _Session extends SessionController {
  _Session(this.avatarVersion);

  final String? avatarVersion;

  @override
  SessionState build() {
    final BootstrapUserResponse wire =
        BootstrapUserResponse.fromJson(<String, dynamic>{
          'id': 'user-a',
          'username': 'alice',
          'display_name': 'Zoe',
          'email': 'a@melora.test',
          'role': 'listener',
          'created_at': '2026-01-01T00:00:00Z',
          'avatar_version': avatarVersion,
        });
    return SessionState(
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
        id: wire.id,
        username: wire.username,
        displayName: wire.displayName,
        email: wire.email,
        role: wire.role,
        permissions: const <Permission>{},
        avatarArtworkId: null,
        memberSince: wire.createdAt!,
        trackCount: 0,
        avatarVersion: wire.avatarVersion,
      ),
      permissions: const <Permission>{},
      rememberDevice: false,
      activeSessions: const [],
    );
  }

  @override
  Future<void> refreshActiveSessions() async {}
}

Future<void> _pump(
  WidgetTester tester,
  MeloraShell shell, {
  String? avatarVersion,
}) async {
  tester.view.physicalSize = shell == MeloraShell.mobile
      ? const Size(412, 915)
      : const Size(1400, 900);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final ProviderContainer container = ProviderContainer(
    overrides: [
      platformOverrideProvider.overrideWithValue(shell),
      playbackSchedulerProvider.overrideWithValue((_, _) {}),
      downloadTickSchedulerProvider.overrideWithValue((_, _) => () {}),
      recentlyPlayedControllerProvider.overrideWith(
        _FakeRecentlyPlayedController.new,
      ),
      sessionControllerProvider.overrideWith(() => _Session(avatarVersion)),
      ownAvatarBytesProvider.overrideWith((Ref ref, String version) => _png),
    ],
  );
  addTearDown(container.dispose);
  final Widget screen = shell == MeloraShell.mobile
      ? const HomeScreen()
      : Scaffold(
          body: DesktopTitleBar(
            canGoBack: false,
            canGoForward: false,
            onBack: () {},
            onForward: () {},
            isOnSearch: false,
            searchFocusNode: FocusNode(),
            searchController: TextEditingController(),
            onSearchTap: () {},
          ),
        );
  final GoRouter router = GoRouter(
    routes: <RouteBase>[GoRoute(path: '/', builder: (_, _) => screen)],
  );
  addTearDown(router.dispose);
  await tester.pumpWidget(
    UncontrolledProviderScope(
      container: container,
      child: MaterialApp.router(
        theme: shell == MeloraShell.mobile
            ? MeloraTheme.mobile()
            : MeloraTheme.desktop(),
        routerConfig: router,
      ),
    ),
  );
  await tester.pump();
  await tester.pump();
}

Finder _photo() => find.byWidgetPredicate((Widget w) {
  // `cacheWidth` envuelve la imagen en un `ResizeImage`.
  if (w is! Image) return false;
  final ImageProvider provider = w.image;
  final ImageProvider inner = provider is ResizeImage
      ? provider.imageProvider
      : provider;
  return inner is MemoryImage && inner.bytes == _png;
});

/// Desmonta la pantalla y deja correr los temporizadores de las peticiones de
/// la sesión autenticada, que no interesan a esta prueba.
Future<void> _drain(WidgetTester tester) async {
  await tester.pumpWidget(const SizedBox());
  await tester.pump(const Duration(minutes: 5));
}

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    group(shell.name, () {
      testWidgets('con foto se pinta la imagen y no la inicial', (
        WidgetTester tester,
      ) async {
        await _pump(tester, shell, avatarVersion: 'v1');
        expect(_photo(), findsOneWidget);
        expect(find.text('Z'), findsNothing);
        await _drain(tester);
      });

      testWidgets('sin foto se pinta la inicial', (WidgetTester tester) async {
        await _pump(tester, shell);
        expect(find.text('Z'), findsOneWidget);
        expect(_photo(), findsNothing);
        await _drain(tester);
      });
    });
  }
}
