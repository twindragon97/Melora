// M24a-3 C4: completar el registro desde el formulario del marco 04 hasta
// entrar en la app. El registro pasa por `SessionController.register`, que
// termina por el mismo camino que un login. La respuesta `200` se construye con
// `LoginResponse.fromJson` y la forma que emite el servidor (la misma del
// login), no con un objeto armado a mano.

import 'dart:async';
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
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/data/api/bootstrap_result.dart';
import 'package:melora_client/data/api/handshake_repository.dart';
import 'package:melora_client/data/api/handshake_result.dart';
import 'package:melora_client/data/api/invitations_repository.dart';
import 'package:melora_client/data/api/login_response.dart';
import 'package:melora_client/data/api/login_result.dart';
import 'package:melora_client/data/api/register_result.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/features/onboarding/accept_invite_screen.dart';
import 'package:melora_client/mock/mock_users.dart' as mock_users;
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/ui/primary_button.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_auth_repository.dart';
import '../support/fake_handshake_repository.dart';
import '../support/fake_token_store.dart';

const String _code = '01HZX3K9M4N7P2Q5R8S6T0V1WA';

class _PreviewAdapter implements HttpClientAdapter {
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
    return ResponseBody.fromString(
      jsonEncode(<String, dynamic>{
        'valid': true,
        'server_name': 'music.melora.io',
        'offered_role': 'listener',
        'inviter_display_name': 'joel',
      }),
      200,
      headers: <String, List<String>>{
        Headers.contentTypeHeader: <String>[Headers.jsonContentType],
      },
    );
  }
}

/// El cuerpo `200` de `/auth/register`, idéntico al de `/auth/login`.
LoginResponse _registeredAccount() => LoginResponse.fromJson(
  jsonDecode(
        jsonEncode(<String, dynamic>{
          'access_token': 'AbCdEf0123456789-access-token',
          'token_type': 'Bearer',
          'expires_in': 900,
          'refresh_token': '0f1c2d3e.AbCdEf0123456789-refresh-secret',
          'refresh_expires_in': 7776000,
          'session_id': '0f1c2d3e-session',
          'user': <String, dynamic>{
            'id': '9a8b7c6d-user',
            'username': 'ana',
            'display_name': 'ana',
          },
        }),
      )
      as Map<String, dynamic>,
);

Future<({ProviderContainer container, FakeAuthRepository auth})> _pumpScreen(
  WidgetTester tester,
  MeloraShell shell,
  RegisterHandler handler, {
  BootstrapHandler? bootstrapHandler,
  _PreviewAdapter? previewAdapter,
}) async {
  tester.view.physicalSize = const Size(900, 1600);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final Dio dio = Dio()..httpClientAdapter = previewAdapter ?? _PreviewAdapter();
  final FakeAuthRepository auth = FakeAuthRepository(
    alwaysReturning(const LoginInvalidCredentials()),
    bootstrapHandler: bootstrapHandler,
  )..registerHandler = handler;
  final ProviderContainer container = ProviderContainer(
    overrides: [
      platformOverrideProvider.overrideWithValue(shell),
      handshakeRepositoryProvider.overrideWithValue(
        FakeHandshakeRepository(
          (_) async => HandshakeResult.success(buildHandshakeResponse()),
        ),
      ),
      authRepositoryProvider.overrideWithValue(auth),
      tokenStoreProvider.overrideWithValue(FakeTokenStore()),
      invitationsRepositoryProvider.overrideWithValue(
        DioInvitationsRepository(dio),
      ),
    ],
  );
  addTearDown(container.dispose);
  await tester.runAsync(
    () => container
        .read(sessionControllerProvider.notifier)
        .connect(mock_users.currentServerInfo.url),
  );
  final GoRouter router = GoRouter(
    initialLocation: Routes.acceptInvite,
    routes: <RouteBase>[
      GoRoute(
        path: Routes.acceptInvite,
        builder: (BuildContext context, _) => AcceptInviteScreen(
          onCreateAccount:
              ({
                required String code,
                required String username,
                required String password,
              }) => registerWithSession(
                context,
                code: code,
                username: username,
                password: password,
              ),
        ),
      ),
      GoRoute(path: Routes.login, builder: (_, _) => const Text('LOGIN')),
      GoRoute(path: Routes.home, builder: (_, _) => const Text('HOME')),
    ],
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
  return (container: container, auth: auth);
}

Future<void> _settle(WidgetTester tester) async {
  for (int i = 0; i < 12; i++) {
    await tester.pump(const Duration(milliseconds: 10));
  }
}

Future<void> _openForm(
  WidgetTester tester, {
  String username = 'ana',
  String password = 'secret-pass-1',
}) async {
  await tester.enterText(find.byType(TextField), _code);
  await tester.pump();
  await tester.tap(find.text(AppStrings.acceptInviteContinue));
  await _settle(tester);
  final Finder fields = find.byType(TextField);
  await tester.enterText(fields.at(0), username);
  await tester.enterText(fields.at(1), password);
  await tester.enterText(fields.at(2), password);
  await tester.pump();
}

Future<void> _tapCreate(WidgetTester tester) async {
  await tester.tap(find.text(AppStrings.acceptInviteCreateAccount));
  await _settle(tester);
}

PrimaryButton _button(WidgetTester tester) =>
    tester.widget<PrimaryButton>(find.byType(PrimaryButton));

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    group('registro: $shell', () {
      testWidgets('éxito: sesión iniciada y navegación a Home', (tester) async {
        final setUp = await _pumpScreen(
          tester,
          shell,
          () async => RegisterSuccess(_registeredAccount()),
        );
        await _openForm(tester);

        await _tapCreate(tester);
        await tester.pumpAndSettle();

        final SessionState state = setUp.container.read(
          sessionControllerProvider,
        );
        expect(state.phase, ConnectionPhase.authenticated);
        expect(state.tokens?.accessToken, 'AbCdEf0123456789-access-token');
        expect(find.text('HOME'), findsOneWidget);
        expect(setUp.auth.registerCalls.single, containsPair('code', _code));
        expect(
          setUp.auth.registerCalls.single,
          containsPair('username', 'ana'),
        );
        expect(
          setUp.auth.registerCalls.single,
          containsPair('remember_device', true),
        );
      });

      testWidgets('el usuario se recorta antes de enviarlo', (tester) async {
        final setUp = await _pumpScreen(
          tester,
          shell,
          () async => const RegisterFailure(),
        );
        await _openForm(tester, username: '  ana  ');

        await _tapCreate(tester);

        expect(setUp.auth.registerCalls.single['username'], 'ana');
      });

      for (final String invalid in <String>[
        'ana lopez',
        '12345',
        'añade',
        'a' * 65,
      ]) {
        testWidgets('usuario «$invalid» inválido: sin petición', (
          tester,
        ) async {
          final setUp = await _pumpScreen(
            tester,
            shell,
            () async => RegisterSuccess(_registeredAccount()),
          );
          await _openForm(tester, username: invalid);

          await _tapCreate(tester);

          expect(setUp.auth.registerCalls, isEmpty);
          expect(
            find.text(AppStrings.acceptInviteUsernameInvalid),
            findsOneWidget,
          );
        });
      }

      testWidgets('auth.username_taken marca el campo de usuario', (
        tester,
      ) async {
        await _pumpScreen(
          tester,
          shell,
          () async => const RegisterUsernameTaken(),
        );
        await _openForm(tester);

        await _tapCreate(tester);

        expect(find.text(AppStrings.acceptInviteUsernameTaken), findsOneWidget);
        expect(_button(tester).onPressed, isNotNull);
      });

      testWidgets('auth.username_invalid del servidor marca el campo', (
        tester,
      ) async {
        await _pumpScreen(
          tester,
          shell,
          () async => const RegisterUsernameInvalid(),
        );
        await _openForm(tester);

        await _tapCreate(tester);

        expect(
          find.text(AppStrings.acceptInviteUsernameInvalid),
          findsOneWidget,
        );
      });

      testWidgets('auth.password_policy pone el detail en la contraseña', (
        tester,
      ) async {
        await _pumpScreen(
          tester,
          shell,
          () async =>
              const RegisterPasswordPolicy('Too short for this server.'),
        );
        await _openForm(tester);

        await _tapCreate(tester);

        expect(find.text('Too short for this server.'), findsOneWidget);
      });

      testWidgets('auth.invitation_invalid ofrece volver a pegar otro código', (
        tester,
      ) async {
        await _pumpScreen(
          tester,
          shell,
          () async => const RegisterInvitationInvalid(),
        );
        await _openForm(tester);

        await _tapCreate(tester);

        expect(find.text(AppStrings.acceptInviteNoLongerValid), findsOneWidget);
        expect(find.text(AppStrings.acceptInvitePasteTitle), findsOneWidget);
        expect(find.text(AppStrings.acceptInviteContinue), findsOneWidget);
      });

      testWidgets('429 espera: no marca ningún campo y bloquea el botón', (
        tester,
      ) async {
        await _pumpScreen(
          tester,
          shell,
          () async => const RegisterRateLimited(Duration(seconds: 30)),
        );
        await _openForm(tester);

        await _tapCreate(tester);

        expect(find.text(AppStrings.acceptInviteRateLimited), findsOneWidget);
        expect(_button(tester).onPressed, isNull);
        expect(find.text(AppStrings.acceptInviteUsernameTaken), findsNothing);

        await tester.pump(const Duration(seconds: 31));
        expect(find.text(AppStrings.acceptInviteRateLimited), findsNothing);
        expect(_button(tester).onPressed, isNotNull);
      });

      testWidgets('503 journal.unavailable: inténtalo luego', (tester) async {
        await _pumpScreen(
          tester,
          shell,
          () async => const RegisterUnavailable(),
        );
        await _openForm(tester);

        await _tapCreate(tester);

        expect(
          find.text(AppStrings.acceptInviteRegisterUnavailable),
          findsOneWidget,
        );
      });

      testWidgets('error de red: reintentable, conserva lo escrito', (
        tester,
      ) async {
        final setUp = await _pumpScreen(
          tester,
          shell,
          () async => const RegisterFailure(),
        );
        await _openForm(tester);

        await _tapCreate(tester);

        expect(
          find.text(AppStrings.acceptInviteRegisterFailed),
          findsOneWidget,
        );
        expect(_button(tester).onPressed, isNotNull);
        await _tapCreate(tester);
        expect(setUp.auth.registerCalls, hasLength(2));
      });

      testWidgets('mientras envía: «Creating account…» y sin doble envío', (
        tester,
      ) async {
        final Completer<RegisterResult> pending = Completer<RegisterResult>();
        final setUp = await _pumpScreen(tester, shell, () => pending.future);
        await _openForm(tester);

        await tester.tap(find.text(AppStrings.acceptInviteCreateAccount));
        await tester.pump();

        expect(
          find.text(AppStrings.acceptInviteCreatingAccount),
          findsOneWidget,
        );
        expect(_button(tester).onPressed, isNull);
        await tester.tap(
          find.text(AppStrings.acceptInviteCreatingAccount),
          warnIfMissed: false,
        );
        await tester.pump();
        expect(setUp.auth.registerCalls, hasLength(1));

        pending.complete(const RegisterFailure());
        await _settle(tester);
        expect(find.text(AppStrings.acceptInviteCreateAccount), findsOneWidget);
      });

      testWidgets('cuenta creada sin sesión: lleva al login, no reintenta', (
        tester,
      ) async {
        final setUp = await _pumpScreen(
          tester,
          shell,
          () async => RegisterSuccess(_registeredAccount()),
          bootstrapHandler: ({required String baseUrl}) async =>
              const BootstrapFailure(),
        );
        await _openForm(tester);

        await _tapCreate(tester);

        expect(
          find.text(AppStrings.acceptInviteSessionNotEstablished),
          findsOneWidget,
        );
        expect(
          setUp.container.read(sessionControllerProvider).phase,
          isNot(ConnectionPhase.authenticated),
        );
        // El código ya está gastado: reintentar daría «invitación no válida».
        expect(_button(tester).onPressed, isNull);
        expect(find.text(AppStrings.acceptInviteBackToSignIn), findsOneWidget);
        expect(find.text(AppStrings.acceptInviteUseAnotherCode), findsNothing);
        // El login al que se vuelve dice que la cuenta existe, no «perfil».
        expect(
          setUp.container.read(sessionControllerProvider).noticeMessage,
          AppStrings.registerAccountCreatedSignIn,
        );
        expect(
          setUp.container.read(sessionControllerProvider).errorMessage,
          isNull,
        );
      });

      testWidgets('B-S1: un enlace de otro host no cambia el servidor', (
        tester,
      ) async {
        final _PreviewAdapter adapter = _PreviewAdapter();
        final setUp = await _pumpScreen(
          tester,
          shell,
          () async => RegisterSuccess(_registeredAccount()),
          previewAdapter: adapter,
        );
        final Uri configured = Uri.parse(mock_users.currentServerInfo.url);

        await tester.enterText(
          find.byType(TextField),
          'https://evil.example:9999/invite/$_code',
        );
        await tester.pump();
        await tester.tap(find.text(AppStrings.acceptInviteContinue));
        await _settle(tester);
        final Finder fields = find.byType(TextField);
        await tester.enterText(fields.at(0), 'ana');
        await tester.enterText(fields.at(1), 'secret-pass-1');
        await tester.enterText(fields.at(2), 'secret-pass-1');
        await tester.pump();
        await _tapCreate(tester);

        expect(adapter.requests.single.uri.host, configured.host);
        expect(adapter.requests.single.uri.port, configured.port);
        expect(
          Uri.parse(setUp.auth.registerCalls.single['base_url']! as String),
          configured,
        );
      });

      testWidgets('429 y «otro código»: el paso de pegar explica la espera', (
        tester,
      ) async {
        await _pumpScreen(
          tester,
          shell,
          () async => const RegisterRateLimited(Duration(seconds: 30)),
        );
        await _openForm(tester);
        await _tapCreate(tester);

        await tester.tap(find.text(AppStrings.acceptInviteUseAnotherCode));
        await _settle(tester);

        expect(find.text(AppStrings.acceptInvitePasteTitle), findsOneWidget);
        expect(find.text(AppStrings.acceptInviteRateLimited), findsOneWidget);
        expect(_button(tester).onPressed, isNull);

        await tester.pump(const Duration(seconds: 31));
        expect(find.text(AppStrings.acceptInviteRateLimited), findsNothing);
        expect(_button(tester).onPressed, isNotNull);
      });
    });
  }
}
