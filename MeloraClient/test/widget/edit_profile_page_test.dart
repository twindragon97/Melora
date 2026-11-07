// M24a-1b arreglo 6: la subvista «Edit profile» de Ajustes es real. Antes era
// una maqueta de M0 (inicial, «Change» con el aviso «Available once Melora
// connects to a real server», correo vacío). Ahora enseña la foto y el correo
// de la sesión y abre la hoja/el diálogo reales.
library;

import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/routing/routes.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/bootstrap_response.dart';
import 'package:melora_client/data/api/profile_repository.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/features/settings/change_email.dart';
import 'package:melora_client/features/settings/settings_screen.dart';
import 'package:melora_client/state/own_avatar.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

const String _notInPreviewToast =
    'Available once Melora connects to a real server';

final Uint8List _png = base64Decode(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA'
  '60e6kgAAAABJRU5ErkJggg==',
);

class _Adapter implements HttpClientAdapter {
  @override
  void close({bool force = false}) {}

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async => ResponseBody.fromString('', 204);
}

/// El usuario tal como llega en `GET /me/bootstrap`, por el `fromJson` real.
User _userFromServer(String email, String? avatarVersion) {
  final BootstrapUserResponse wire =
      BootstrapUserResponse.fromJson(<String, dynamic>{
        'id': 'user-a',
        'username': 'alice',
        'display_name': 'Old Name',
        'email': email,
        'role': 'listener',
        'created_at': '2026-01-01T00:00:00Z',
        'avatar_version': avatarVersion,
      });
  return User(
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
  );
}

class _Session extends SessionController {
  _Session(this.email, this.avatarVersion);

  final String email;
  final String? avatarVersion;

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
    // La forma que emite `GET /me`, por el `fromJson` real.
    user: _userFromServer(email, avatarVersion),
    permissions: const <Permission>{},
    rememberDevice: false,
    activeSessions: const [],
  );

  @override
  Future<void> refreshActiveSessions() async {}
}

Future<ProviderContainer> _pump(
  WidgetTester tester,
  MeloraShell shell, {
  String email = 'a@melora.test',
  String? avatarVersion,
}) async {
  tester.view.physicalSize = shell == MeloraShell.mobile
      ? const Size(412, 2000)
      : const Size(1400, 2000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final GoRouter router = GoRouter(
    routes: <RouteBase>[
      GoRoute(
        path: '/',
        builder: (BuildContext context, GoRouterState state) =>
            const SettingsSectionScreen(section: 'profile'),
      ),
      GoRoute(
        path: Routes.settingsSectionPattern,
        builder: (BuildContext context, GoRouterState state) =>
            SettingsSectionScreen(section: state.pathParameters['section']!),
      ),
    ],
  );
  addTearDown(router.dispose);
  final ProviderContainer container = ProviderContainer(
    overrides: [
      platformOverrideProvider.overrideWithValue(shell),
      playbackSchedulerProvider.overrideWithValue((_, _) {}),
      toastSchedulerProvider.overrideWithValue((_, _) {}),
      sessionControllerProvider.overrideWith(
        () => _Session(email, avatarVersion),
      ),
      profileRepositoryProvider.overrideWithValue(
        ProfileRepository(Dio()..httpClientAdapter = _Adapter()),
      ),
      ownAvatarBytesProvider.overrideWith((Ref ref, String version) => _png),
    ],
  );
  addTearDown(container.dispose);
  await tester.pumpWidget(
    UncontrolledProviderScope(
      container: container,
      child: MaterialApp.router(
        routerConfig: router,
        theme: shell == MeloraShell.mobile
            ? MeloraTheme.mobile()
            : MeloraTheme.desktop(),
      ),
    ),
  );
  await tester.pumpAndSettle();
  return container;
}

void main() {
  for (final (String name, MeloraShell shell) in <(String, MeloraShell)>[
    ('móvil', MeloraShell.mobile),
    ('escritorio', MeloraShell.desktop),
  ]) {
    group(name, () {
      testWidgets('enseña la foto real y el correo real', (tester) async {
        await _pump(tester, shell, avatarVersion: 'v1');
        final Finder photo = find.byWidgetPredicate((Widget w) {
          // `cacheWidth` envuelve la imagen en un `ResizeImage`.
          if (w is! Image) return false;
          final ImageProvider provider = w.image;
          final ImageProvider inner = provider is ResizeImage
              ? provider.imageProvider
              : provider;
          return inner is MemoryImage && inner.bytes == _png;
        });
        expect(photo, findsOneWidget);
        expect(find.text('a@melora.test'), findsOneWidget);
        expect(find.text('Old Name'), findsWidgets);
      });

      testWidgets('sin correo ofrece «Add email» y lo abre', (tester) async {
        await _pump(tester, shell, email: '');
        expect(find.text(AppStrings.accountAddEmail), findsOneWidget);
        await tester.tap(find.text(AppStrings.accountAddEmail));
        await tester.pumpAndSettle();
        expect(find.byType(ChangeEmailForm), findsOneWidget);
      });

      testWidgets('el correo abre «Change email»', (tester) async {
        await _pump(tester, shell);
        await tester.tap(find.text('a@melora.test'));
        await tester.pumpAndSettle();
        expect(find.byType(ChangeEmailForm), findsOneWidget);
      });

      for (final String label in <String>[
        AppStrings.editProfileChange,
        'Old Name',
      ]) {
        testWidgets('«$label» abre la hoja de edición, sin aviso', (
          tester,
        ) async {
          final ProviderContainer container = await _pump(tester, shell);
          // `.last`: el nombre también está en la tarjeta de la cabecera,
          // que no es pulsable; la fila «Display name» va después.
          await tester.tap(find.text(label).last);
          await tester.pumpAndSettle();
          expect(find.text(AppStrings.editProfileSave), findsOneWidget);
          expect(find.text(_notInPreviewToast), findsNothing);
          expect(container.read(toastControllerProvider).message, isNull);
        });
      }

      testWidgets('tras guardar el nombre la página lo muestra', (
        tester,
      ) async {
        await _pump(tester, shell);
        await tester.tap(find.text(AppStrings.editProfileChange));
        await tester.pumpAndSettle();
        await tester.enterText(find.byType(TextField), 'New Name');
        await tester.tap(find.text(AppStrings.editProfileSave));
        await tester.pumpAndSettle();
        expect(find.text('New Name'), findsWidgets);
        expect(find.text('Old Name'), findsNothing);
      });
    });
  }
}
