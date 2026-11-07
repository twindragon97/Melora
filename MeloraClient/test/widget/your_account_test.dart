// M24a-1b C1: «Your account» con datos reales. «Use my history» pasa por
// `DioPersonalizationSettingsRepository` real con un adaptador que responde con
// la forma del servidor (`{"use_listening_history": bool}`).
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
import 'package:melora_client/data/api/personalization_settings_repository.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/features/settings/settings_screen.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/private_session_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

class _Adapter implements HttpClientAdapter {
  bool stored = true;
  bool failWrites = false;
  final List<RequestOptions> requests = <RequestOptions>[];

  @override
  void close({bool force = false}) {}

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    requests.add(options);
    if (options.method == 'PUT') {
      if (failWrites) {
        return ResponseBody.fromString(
          jsonEncode(<String, dynamic>{
            'type': 'about:blank',
            'title': 'x',
            'status': 500,
            'detail': 'boom',
            'code': 'internal',
            'request_id': 'req-1',
          }),
          500,
          headers: <String, List<String>>{
            Headers.contentTypeHeader: <String>['application/problem+json'],
          },
        );
      }
      stored =
          (options.data as Map<String, dynamic>)['use_listening_history']
              as bool;
    }
    return ResponseBody.fromString(
      jsonEncode(<String, dynamic>{'use_listening_history': stored}),
      200,
      headers: <String, List<String>>{
        Headers.contentTypeHeader: <String>['application/json'],
      },
    );
  }
}

class _Session extends SessionController {
  _Session({required this.user});

  final User user;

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
    user: user,
    permissions: const <Permission>{},
    rememberDevice: false,
    activeSessions: const [],
  );

  @override
  Future<void> refreshActiveSessions() async {}
}

User _user({
  String username = 'joel',
  String displayName = 'Joel R',
  String email = 'joel@melora.io',
  Role role = Role.owner,
}) => User(
  id: 'user-a',
  username: username,
  displayName: displayName,
  email: email,
  role: role,
  permissions: const <Permission>{},
  avatarArtworkId: null,
  memberSince: DateTime.utc(2026),
  trackCount: 0,
);

class _Pushes extends NavigatorObserver {
  int pushes = 0;

  @override
  void didPush(Route<dynamic> route, Route<dynamic>? previousRoute) {
    pushes++;
  }
}

late ProviderContainer _container;

Future<(_Adapter, _Pushes)> _pump(
  WidgetTester tester,
  MeloraShell shell, {
  User? user,
}) async {
  tester.view.physicalSize = shell == MeloraShell.mobile
      ? const Size(412, 2400)
      : const Size(1400, 2400);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final _Adapter adapter = _Adapter();
  final _Pushes observer = _Pushes();
  final GoRouter router = GoRouter(
    observers: <NavigatorObserver>[observer],
    routes: <RouteBase>[
      GoRoute(
        path: '/',
        builder: (BuildContext context, GoRouterState state) =>
            const SettingsSectionScreen(section: 'account'),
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
        () => _Session(user: user ?? _user()),
      ),
      personalizationSettingsRepositoryProvider.overrideWithValue(
        DioPersonalizationSettingsRepository(
          Dio()..httpClientAdapter = adapter,
        ),
      ),
    ],
  );
  addTearDown(container.dispose);
  _container = container;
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
  return (adapter, observer);
}

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    group('Your account ($shell)', () {
      testWidgets('hero: nombre, rol e inicial', (WidgetTester tester) async {
        await _pump(tester, shell);
        expect(find.text(AppStrings.profileAccount), findsOneWidget);
        expect(find.text('Joel R'), findsOneWidget);
        // D09: escritorio añade el host del servidor; el 09 móvil sólo el rol.
        expect(
          find.text(
            shell == MeloraShell.desktop ? 'Owner · melora.test' : 'Owner',
          ),
          findsOneWidget,
        );
        expect(find.text('J'), findsOneWidget);
        expect(
          find.text(
            shell == MeloraShell.desktop
                ? AppStrings.profileEditProfile
                : AppStrings.accountEditPill,
          ),
          findsOneWidget,
        );
      });

      testWidgets('hero: sin nombre visible usa el usuario y su rol', (
        WidgetTester tester,
      ) async {
        await _pump(
          tester,
          shell,
          user: _user(displayName: '', role: Role.listener),
        );
        expect(find.text('joel'), findsOneWidget);
        expect(
          find.text(
            shell == MeloraShell.desktop ? 'Listener · melora.test' : 'Listener',
          ),
          findsOneWidget,
        );
      });

      testWidgets('correo: lo muestra, o ofrece «Add email»', (
        WidgetTester tester,
      ) async {
        await _pump(tester, shell);
        expect(find.text('joel@melora.io'), findsOneWidget);
        expect(find.text(AppStrings.accountEmailChangePill), findsOneWidget);
      });

      testWidgets('sin correo ofrece «Add email»', (WidgetTester tester) async {
        await _pump(tester, shell, user: _user(email: ''));
        expect(find.text(AppStrings.accountAddEmail), findsOneWidget);
      });

      testWidgets('2FA: visible, «Coming soon» y pulsarla no hace nada', (
        WidgetTester tester,
      ) async {
        final (_, _Pushes observer) = await _pump(tester, shell);
        expect(find.text(AppStrings.accountTwoFactor), findsOneWidget);
        expect(find.text(AppStrings.accountComingSoon), findsOneWidget);
        final int before = observer.pushes;
        await tester.tap(find.text(AppStrings.accountTwoFactor));
        await tester.pumpAndSettle();
        expect(observer.pushes, before);
        expect(find.byType(Dialog), findsNothing);
        expect(find.byType(SnackBar), findsNothing);
        expect(find.text(AppStrings.profileAccount), findsOneWidget);
      });

      testWidgets('«Private session»: se pinta y conmuta el proveedor', (
        WidgetTester tester,
      ) async {
        await _pump(tester, shell);
        final PrivateSessionController privateSession = _container.read(
          privateSessionControllerProvider.notifier,
        );
        expect(find.text(AppStrings.privacyPrivateSession), findsOneWidget);
        expect(
          find.text(AppStrings.privacyPrivateSessionOffSub),
          findsOneWidget,
        );
        expect(privateSession.isActive, isFalse);

        await tester.tap(find.text(AppStrings.privacyPrivateSession));
        await tester.pumpAndSettle();
        expect(privateSession.isActive, isTrue);
        expect(
          find.text(AppStrings.privacyPrivateSessionOffSub),
          findsNothing,
        );

        await tester.tap(find.text(AppStrings.privacyPrivateSession));
        await tester.pumpAndSettle();
        expect(privateSession.isActive, isFalse);
        expect(
          find.text(AppStrings.privacyPrivateSessionOffSub),
          findsOneWidget,
        );
      });

      testWidgets('«Sign out everywhere» vive donde dice el diseño', (
        WidgetTester tester,
      ) async {
        await _pump(tester, shell);
        final Finder signOut = find.text(AppStrings.accountSignOutAll);
        expect(signOut, findsOneWidget);
        expect(
          find.text(AppStrings.accountSignOutAllSub),
          shell == MeloraShell.desktop ? findsOneWidget : findsNothing,
        );
        if (shell == MeloraShell.desktop) {
          // Entre «Security» y «Privacy»: dentro del grupo de seguridad.
          final double security = tester
              .getTopLeft(find.text(AppStrings.accountSecurity.toUpperCase()))
              .dy;
          final double privacy = tester
              .getTopLeft(find.text(AppStrings.profilePrivacy.toUpperCase()))
              .dy;
          final double y = tester.getTopLeft(signOut).dy;
          expect(y, greaterThan(security));
          expect(y, lessThan(privacy));
        }
      });

      testWidgets('«Use my history» lee, conmuta y escribe', (
        WidgetTester tester,
      ) async {
        final (_Adapter adapter, _) = await _pump(tester, shell);
        expect(find.text(AppStrings.accountUseHistory), findsOneWidget);
        expect(adapter.requests.any((r) => r.method == 'GET'), isTrue);
        await tester.tap(find.text(AppStrings.accountUseHistory));
        await tester.pumpAndSettle();
        expect(adapter.stored, isFalse);
        final RequestOptions put = adapter.requests.lastWhere(
          (r) => r.method == 'PUT',
        );
        expect(put.data, <String, dynamic>{'use_listening_history': false});
        expect(find.text(AppStrings.privacyUseHistorySaveFailed), findsNothing);
      });

      testWidgets(
        '«Use my history»: si falla, marca persistente y estado real',
        (WidgetTester tester) async {
          final (_Adapter adapter, _) = await _pump(tester, shell);
          adapter.failWrites = true;
          await tester.tap(find.text(AppStrings.accountUseHistory));
          await tester.pumpAndSettle();
          expect(adapter.stored, isTrue);
          expect(
            find.textContaining("Couldn't"),
            findsWidgets,
            reason: 'el fallo deja una marca que no desaparece',
          );
        },
      );
    });
  }
}
