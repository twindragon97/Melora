// M24a-3 C3: entrada «Accept invite» en el login, paso de pegar el código y
// formulario del marco 04, en las dos shells. Habla con el
// `DioInvitationsRepository` real contra un adaptador que responde con la
// forma que emite el contrato (ADR-0039 §2), así que `fromJson` también corre.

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
import 'package:melora_client/data/api/handshake_repository.dart';
import 'package:melora_client/data/api/handshake_result.dart';
import 'package:melora_client/data/api/invitations_repository.dart';
import 'package:melora_client/data/api/login_result.dart';
import 'package:melora_client/data/api/register_result.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/features/onboarding/accept_invite_screen.dart';
import 'package:melora_client/features/onboarding/login_screen.dart';
import 'package:melora_client/mock/mock_users.dart' as mock_users;
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/ui/primary_button.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_auth_repository.dart';
import '../support/fake_handshake_repository.dart';
import '../support/fake_token_store.dart';

const String _code = '01HZX3K9M4N7P2Q5R8S6T0V1WA';

class _PreviewAdapter implements HttpClientAdapter {
  _PreviewAdapter(this.statusCode, this.body, {this.headers = const {}});

  final int statusCode;
  final Object? body;
  final Map<String, List<String>> headers;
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
      body == null ? '' : jsonEncode(body),
      statusCode,
      headers: <String, List<String>>{
        Headers.contentTypeHeader: <String>[Headers.jsonContentType],
        ...headers,
      },
    );
  }
}

Map<String, dynamic> _validBody({String role = 'listener'}) =>
    <String, dynamic>{
      'valid': true,
      'server_name': 'music.melora.io',
      'offered_role': role,
      'inviter_display_name': 'joel',
    };

Future<({ProviderContainer container, _PreviewAdapter adapter})> _setUp(
  WidgetTester tester,
  MeloraShell shell,
  _PreviewAdapter adapter,
) async {
  tester.view.physicalSize = const Size(900, 1600);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final Dio dio = Dio();
  dio.httpClientAdapter = adapter;
  final ProviderContainer container = ProviderContainer(
    overrides: [
      platformOverrideProvider.overrideWithValue(shell),
      handshakeRepositoryProvider.overrideWithValue(
        FakeHandshakeRepository(
          (_) async => HandshakeResult.success(buildHandshakeResponse()),
        ),
      ),
      authRepositoryProvider.overrideWithValue(
        FakeAuthRepository(alwaysReturning(const LoginInvalidCredentials())),
      ),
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
  return (container: container, adapter: adapter);
}

Widget _wrap(ProviderContainer container, MeloraShell shell, Widget child) {
  return UncontrolledProviderScope(
    container: container,
    child: MaterialApp(
      theme: shell == MeloraShell.mobile
          ? MeloraTheme.mobile()
          : MeloraTheme.desktop(),
      home: child,
    ),
  );
}

Future<void> _submitCode(WidgetTester tester, String text) async {
  await tester.enterText(find.byType(TextField), text);
  await tester.pump();
  await tester.tap(find.text(AppStrings.acceptInviteContinue));
  // La petición nace en la zona falsa del test, así que hay que bombear
  // varias veces para que Dio avance por sus eventos.
  for (int i = 0; i < 5; i++) {
    await tester.pump(const Duration(milliseconds: 10));
  }
}

PrimaryButton _createButton(WidgetTester tester) =>
    tester.widget<PrimaryButton>(
      find.widgetWithText(PrimaryButton, AppStrings.acceptInviteCreateAccount),
    );

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    group('aceptar invitación: $shell', () {
      testWidgets('el login ofrece «Accept invite» y lleva al paso de pegar', (
        WidgetTester tester,
      ) async {
        final setUp = await _setUp(tester, shell, _PreviewAdapter(200, {}));
        final GoRouter router = GoRouter(
          initialLocation: Routes.login,
          routes: <RouteBase>[
            GoRoute(path: Routes.login, builder: (_, _) => const LoginScreen()),
            GoRoute(
              path: Routes.acceptInvite,
              builder: (_, _) => const AcceptInviteScreen(),
            ),
          ],
        );
        addTearDown(router.dispose);
        await tester.pumpWidget(
          UncontrolledProviderScope(
            container: setUp.container,
            child: MaterialApp.router(
              theme: shell == MeloraShell.mobile
                  ? MeloraTheme.mobile()
                  : MeloraTheme.desktop(),
              routerConfig: router,
            ),
          ),
        );

        await tester.tap(find.text(AppStrings.acceptInviteEntry));
        await tester.pumpAndSettle();

        expect(find.text(AppStrings.acceptInvitePasteTitle), findsOneWidget);
      });

      testWidgets('un código inválido en local no hace ninguna petición', (
        WidgetTester tester,
      ) async {
        final setUp = await _setUp(tester, shell, _PreviewAdapter(200, {}));
        await tester.pumpWidget(
          _wrap(setUp.container, shell, const AcceptInviteScreen()),
        );

        await _submitCode(tester, 'ABC-123');

        expect(find.text(AppStrings.acceptInviteInvalidCode), findsOneWidget);
        expect(setUp.adapter.requests, isEmpty);
      });

      testWidgets('B-S1: un enlace de otro host no cambia el servidor', (
        WidgetTester tester,
      ) async {
        final setUp = await _setUp(
          tester,
          shell,
          _PreviewAdapter(200, _validBody()),
        );
        await tester.pumpWidget(
          _wrap(setUp.container, shell, const AcceptInviteScreen()),
        );
        final Uri configured = Uri.parse(mock_users.currentServerInfo.url);

        await _submitCode(tester, 'https://evil.example:9999/invite/$_code');

        final Uri requested = setUp.adapter.requests.single.uri;
        expect(requested.host, configured.host);
        expect(requested.port, configured.port);
      });

      testWidgets('B-S3: el campo del código no se autocorrige ni sugiere', (
        WidgetTester tester,
      ) async {
        final setUp = await _setUp(tester, shell, _PreviewAdapter(200, {}));
        await tester.pumpWidget(
          _wrap(setUp.container, shell, const AcceptInviteScreen()),
        );

        final TextField field = tester.widget<TextField>(
          find.byType(TextField),
        );

        expect(field.autocorrect, isFalse);
        expect(field.enableSuggestions, isFalse);
      });

      testWidgets('manda el código normalizado aunque se pegue el enlace', (
        WidgetTester tester,
      ) async {
        final setUp = await _setUp(
          tester,
          shell,
          _PreviewAdapter(200, _validBody()),
        );
        await tester.pumpWidget(
          _wrap(setUp.container, shell, const AcceptInviteScreen()),
        );

        await _submitCode(
          tester,
          'http://10.0.2.2:8000/invite/lohzx3-k9m4n7-p2q5r8-s6t0v1-wa',
        );

        expect(setUp.adapter.requests, hasLength(1));
        expect(
          setUp.adapter.requests.single.path,
          endsWith('/api/v1/invitations/preview'),
        );
        expect(setUp.adapter.requests.single.data, <String, dynamic>{
          'code': '10HZX3K9M4N7P2Q5R8S6T0V1WA',
        });
      });

      for (final (String? reason, String text) in <(String?, String)>[
        ('expired', AppStrings.acceptInviteExpiredOrRevoked),
        ('revoked', AppStrings.acceptInviteExpiredOrRevoked),
        ('used', AppStrings.acceptInviteAlreadyUsed),
        (null, AppStrings.acceptInviteInvalidCode),
      ]) {
        testWidgets('reason $reason dice «$text»', (WidgetTester tester) async {
          final setUp = await _setUp(
            tester,
            shell,
            _PreviewAdapter(200, <String, dynamic>{
              'valid': false,
              'reason': ?reason,
            }),
          );
          await tester.pumpWidget(
            _wrap(setUp.container, shell, const AcceptInviteScreen()),
          );

          await _submitCode(tester, _code);

          expect(find.text(text), findsOneWidget);
          expect(find.text(AppStrings.acceptInviteCreateAccount), findsNothing);
        });
      }

      testWidgets('un 429 pide esperar y no dice que el código no vale', (
        WidgetTester tester,
      ) async {
        final setUp = await _setUp(
          tester,
          shell,
          _PreviewAdapter(
            429,
            <String, dynamic>{'code': 'rate_limited'},
            headers: <String, List<String>>{
              'retry-after': <String>['30'],
            },
          ),
        );
        await tester.pumpWidget(
          _wrap(setUp.container, shell, const AcceptInviteScreen()),
        );

        await _submitCode(tester, _code);

        expect(find.text(AppStrings.acceptInviteRateLimited), findsOneWidget);
        expect(find.text(AppStrings.acceptInviteInvalidCode), findsNothing);
        final PrimaryButton button = tester.widget<PrimaryButton>(
          find.byType(PrimaryButton),
        );
        expect(button.onPressed, isNull);

        // Pasado el Retry-After el botón vuelve y el aviso se va.
        await tester.pump(const Duration(seconds: 31));
        expect(find.text(AppStrings.acceptInviteRateLimited), findsNothing);
        expect(
          tester.widget<PrimaryButton>(find.byType(PrimaryButton)).onPressed,
          isNotNull,
        );
      });

      testWidgets('un 503 no dice que el código no vale', (
        WidgetTester tester,
      ) async {
        final setUp = await _setUp(
          tester,
          shell,
          _PreviewAdapter(503, <String, dynamic>{'code': 'unavailable'}),
        );
        await tester.pumpWidget(
          _wrap(setUp.container, shell, const AcceptInviteScreen()),
        );

        await _submitCode(tester, _code);

        expect(find.text(AppStrings.acceptInviteUnreachable), findsOneWidget);
        expect(find.text(AppStrings.acceptInviteInvalidCode), findsNothing);
      });

      testWidgets('valid muestra título, invitador y rol User', (
        WidgetTester tester,
      ) async {
        final setUp = await _setUp(
          tester,
          shell,
          _PreviewAdapter(200, _validBody()),
        );
        await tester.pumpWidget(
          _wrap(setUp.container, shell, const AcceptInviteScreen()),
        );

        await _submitCode(tester, _code);

        expect(find.text('Join music.melora.io'), findsOneWidget);
        expect(
          find.textContaining('joel invited you as a User.'),
          findsOneWidget,
        );
        expect(find.text(AppStrings.acceptInviteUsernameHint), findsOneWidget);
        expect(find.text('CONFIRM PASSWORD'), findsOneWidget);
        expect(
          find.text('Letters, numbers, dots, dashes and underscores.'),
          findsOneWidget,
        );
      });

      testWidgets('valid con rol admin muestra Admin', (
        WidgetTester tester,
      ) async {
        final setUp = await _setUp(
          tester,
          shell,
          _PreviewAdapter(200, _validBody(role: 'admin')),
        );
        await tester.pumpWidget(
          _wrap(setUp.container, shell, const AcceptInviteScreen()),
        );

        await _submitCode(tester, _code);

        expect(
          find.textContaining('joel invited you as an Admin.'),
          findsOneWidget,
        );
      });

      testWidgets('contraseñas distintas: «Passwords do not match.»', (
        WidgetTester tester,
      ) async {
        final setUp = await _setUp(
          tester,
          shell,
          _PreviewAdapter(200, _validBody()),
        );
        await tester.pumpWidget(
          _wrap(setUp.container, shell, const AcceptInviteScreen()),
        );
        await _submitCode(tester, _code);

        final Finder fields = find.byType(TextField);
        await tester.enterText(fields.at(0), 'ana');
        await tester.enterText(fields.at(1), 'secret-pass-1');
        await tester.enterText(fields.at(2), 'secret-pass-2');
        await tester.pump();

        expect(
          find.text(AppStrings.acceptInvitePasswordsDoNotMatch),
          findsOneWidget,
        );
        expect(_createButton(tester).onPressed, isNull);

        await tester.enterText(fields.at(2), 'secret-pass-1');
        await tester.pump();
        expect(
          find.text(AppStrings.acceptInvitePasswordsDoNotMatch),
          findsNothing,
        );
      });

      testWidgets('sin callback de registro el botón queda deshabilitado', (
        WidgetTester tester,
      ) async {
        final setUp = await _setUp(
          tester,
          shell,
          _PreviewAdapter(200, _validBody()),
        );
        await tester.pumpWidget(
          _wrap(setUp.container, shell, const AcceptInviteScreen()),
        );
        await _submitCode(tester, _code);
        final Finder fields = find.byType(TextField);
        await tester.enterText(fields.at(0), 'ana');
        await tester.enterText(fields.at(1), 'secret-pass-1');
        await tester.enterText(fields.at(2), 'secret-pass-1');
        await tester.pump();

        expect(_createButton(tester).onPressed, isNull);
      });

      testWidgets('con callback inyectado, el botón lo llama con el código', (
        WidgetTester tester,
      ) async {
        final setUp = await _setUp(
          tester,
          shell,
          _PreviewAdapter(200, _validBody()),
        );
        final List<String> calls = <String>[];
        await tester.pumpWidget(
          _wrap(
            setUp.container,
            shell,
            AcceptInviteScreen(
              onCreateAccount:
                  ({
                    required String code,
                    required String username,
                    required String password,
                  }) async {
                    calls.add('$code|$username|$password');
                    return const RegisterFailure();
                  },
            ),
          ),
        );
        await _submitCode(tester, _code);
        final Finder fields = find.byType(TextField);
        await tester.enterText(fields.at(0), 'ana');
        await tester.enterText(fields.at(1), 'secret-pass-1');
        await tester.enterText(fields.at(2), 'secret-pass-1');
        await tester.pump();

        await tester.tap(find.text(AppStrings.acceptInviteCreateAccount));

        expect(calls, <String>['$_code|ana|secret-pass-1']);
      });
    });
  }
}
