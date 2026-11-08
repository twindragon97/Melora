// M24a-4 C2: entrada «Reset password» en el login y pantalla de canje, en las
// dos shells. Habla con el `DioPasswordResetRepository` real contra un
// adaptador con la forma exacta del contrato: `204` sin cuerpo y problem+json.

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
import 'package:melora_client/data/api/login_result.dart';
import 'package:melora_client/data/api/password_reset_repository.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/features/onboarding/login_screen.dart';
import 'package:melora_client/features/onboarding/reset_password_screen.dart';
import 'package:melora_client/mock/mock_users.dart' as mock_users;
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/ui/field_box.dart';
import 'package:melora_client/ui/primary_button.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_auth_repository.dart';
import '../support/fake_handshake_repository.dart';
import '../support/fake_token_store.dart';

const String _code = 'ABCD-EFGH-JKMN-PQRS-TVWX';
const String _canonical = 'ABCDEFGHJKMNPQRSTVWX';
const String _link = 'http://10.0.2.2:8000/reset#$_code';
const String _password = 'correct horse battery';

class _RedeemAdapter implements HttpClientAdapter {
  _RedeemAdapter(this.statusCode, this.body, {this.headers = const {}});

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
        if (body != null)
          Headers.contentTypeHeader: <String>['application/problem+json'],
        ...headers,
      },
    );
  }
}

_RedeemAdapter _noContent() => _RedeemAdapter(204, null);

_RedeemAdapter _invalid() => _RedeemAdapter(400, <String, dynamic>{
  'type': 'about:blank',
  'title': 'Bad Request',
  'status': 400,
  'code': 'auth.reset_invalid',
});

_RedeemAdapter _rateLimited() => _RedeemAdapter(
  429,
  <String, dynamic>{'status': 429, 'code': 'rate_limited'},
  headers: <String, List<String>>{
    'retry-after': <String>['30'],
  },
);

Future<ProviderContainer> _setUp(
  WidgetTester tester,
  MeloraShell shell,
  _RedeemAdapter adapter,
) async {
  tester.view.physicalSize = const Size(900, 1600);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final Dio dio = Dio()..httpClientAdapter = adapter;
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
      passwordResetRepositoryProvider.overrideWithValue(
        DioPasswordResetRepository(dio),
      ),
    ],
  );
  addTearDown(container.dispose);
  await tester.runAsync(
    () => container
        .read(sessionControllerProvider.notifier)
        .connect(mock_users.currentServerInfo.url),
  );
  return container;
}

Future<GoRouter> _pumpApp(
  WidgetTester tester,
  ProviderContainer container,
  MeloraShell shell, {
  String initial = Routes.resetPassword,
}) async {
  final GoRouter router = GoRouter(
    initialLocation: initial,
    routes: <RouteBase>[
      GoRoute(path: Routes.login, builder: (_, _) => const LoginScreen()),
      GoRoute(
        path: Routes.resetPassword,
        builder: (_, _) => const ResetPasswordScreen(),
      ),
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
  await tester.pumpAndSettle();
  return router;
}

Future<void> _fillAndSubmit(
  WidgetTester tester, {
  String code = _link,
  String password = _password,
  String confirm = _password,
}) async {
  final Finder fields = find.byType(TextField);
  await tester.enterText(fields.at(0), code);
  await tester.enterText(fields.at(1), password);
  await tester.enterText(fields.at(2), confirm);
  await tester.pump();
  await tester.tap(find.text(AppStrings.resetPasswordSubmit));
  // La petición nace en la zona falsa del test: se bombea para que Dio avance.
  for (int i = 0; i < 5; i++) {
    await tester.pump(const Duration(milliseconds: 10));
  }
}

List<String> _passwords(WidgetTester tester) => tester
    .widgetList<TextField>(find.byType(TextField))
    .skip(1)
    .map((TextField field) => field.controller!.text)
    .toList();

void main() {
  group('DioPasswordResetRepository', () {
    Future<PasswordResetResult> redeem(_RedeemAdapter adapter) {
      final Dio dio = Dio()..httpClientAdapter = adapter;
      return DioPasswordResetRepository(dio).redeem(
        baseUrl: 'http://h:8000/',
        code: _canonical,
        newPassword: ' pw ',
      );
    }

    test(
      '204 sin cuerpo es éxito y la petición lleva code y new_password',
      () async {
        final _RedeemAdapter adapter = _noContent();
        expect(await redeem(adapter), isA<PasswordResetSuccess>());
        expect(
          adapter.requests.single.uri.toString(),
          'http://h:8000/api/v1/auth/credential-reset/redeem',
        );
        expect(adapter.requests.single.data, <String, dynamic>{
          'code': _canonical,
          'new_password': ' pw ',
        });
      },
    );

    test('400 auth.reset_invalid es inválido', () async {
      expect(await redeem(_invalid()), isA<PasswordResetInvalid>());
    });

    test('429 trae los segundos de Retry-After', () async {
      final PasswordResetResult result = await redeem(_rateLimited());
      expect(
        result,
        isA<PasswordResetRateLimited>().having(
          (PasswordResetRateLimited r) => r.retryAfter,
          'retryAfter',
          const Duration(seconds: 30),
        ),
      );
    });

    test('503 es no disponible; 500 y un 400 con otro código, fallo', () async {
      expect(
        await redeem(
          _RedeemAdapter(503, <String, dynamic>{'code': 'unavailable'}),
        ),
        isA<PasswordResetUnavailable>(),
      );
      expect(
        await redeem(_RedeemAdapter(500, <String, dynamic>{'code': 'x'})),
        isA<PasswordResetFailure>(),
      );
      expect(
        await redeem(_RedeemAdapter(400, <String, dynamic>{'code': 'x'})),
        isA<PasswordResetFailure>(),
      );
    });
  });

  for (final MeloraShell shell in MeloraShell.values) {
    group('reset password: $shell', () {
      testWidgets('el login ofrece «Reset password» y lleva a la pantalla', (
        WidgetTester tester,
      ) async {
        final ProviderContainer container = await _setUp(
          tester,
          shell,
          _noContent(),
        );
        await _pumpApp(tester, container, shell, initial: Routes.login);

        await tester.tap(find.text(AppStrings.resetPasswordEntry));
        await tester.pumpAndSettle();

        expect(find.text(AppStrings.resetPasswordSubmit), findsOneWidget);
      });

      testWidgets('(a) enlace entero: la petición lleva sólo el código y '
          'el éxito vuelve al login con el aviso', (WidgetTester tester) async {
        final _RedeemAdapter adapter = _noContent();
        final ProviderContainer container = await _setUp(
          tester,
          shell,
          adapter,
        );
        await _pumpApp(tester, container, shell);

        await _fillAndSubmit(tester);
        await tester.pumpAndSettle();

        expect(adapter.requests.single.data, <String, dynamic>{
          'code': _canonical,
          'new_password': _password,
        });
        expect(find.byType(LoginScreen), findsOneWidget);
        expect(find.text(AppStrings.resetPasswordDone), findsOneWidget);
      });

      testWidgets('(b) auth.reset_invalid: mensaje persistente y '
          'contraseñas conservadas', (WidgetTester tester) async {
        final ProviderContainer container = await _setUp(
          tester,
          shell,
          _invalid(),
        );
        await _pumpApp(tester, container, shell);

        await _fillAndSubmit(tester);
        await tester.pump(const Duration(seconds: 5));

        expect(find.text(AppStrings.resetPasswordInvalid), findsOneWidget);
        expect(_passwords(tester), <String>[_password, _password]);
        expect(find.byType(ResetPasswordScreen), findsOneWidget);
      });

      testWidgets(
        '(c) contraseña corta o distinta: error local, sin petición',
        (WidgetTester tester) async {
          final _RedeemAdapter adapter = _noContent();
          final ProviderContainer container = await _setUp(
            tester,
            shell,
            adapter,
          );
          await _pumpApp(tester, container, shell);

          await _fillAndSubmit(tester, password: 'short', confirm: 'short');
          expect(find.text(AppStrings.changePasswordPolicy), findsOneWidget);

          await _fillAndSubmit(tester, confirm: '${_password}x');
          expect(
            find.text(AppStrings.acceptInvitePasswordsDoNotMatch),
            findsOneWidget,
          );
          expect(find.text(AppStrings.changePasswordPolicy), findsNothing);
          expect(
            tester
                .widgetList<FieldBox>(find.byType(FieldBox))
                .map((FieldBox box) => box.hasError),
            <bool>[false, false, true],
          );
          expect(adapter.requests, isEmpty);
        },
      );

      testWidgets('(d) 429: espera visible y persistente aunque cambie el '
          'código', (WidgetTester tester) async {
        final ProviderContainer container = await _setUp(
          tester,
          shell,
          _rateLimited(),
        );
        await _pumpApp(tester, container, shell);

        await _fillAndSubmit(tester);

        expect(
          find.text(AppStrings.resetPasswordRateLimited(30)),
          findsOneWidget,
        );
        expect(find.text(AppStrings.resetPasswordInvalid), findsNothing);
        await tester.enterText(find.byType(TextField).first, 'OTRO-CODIGO');
        await tester.pump();
        expect(
          find.text(AppStrings.resetPasswordRateLimited(30)),
          findsOneWidget,
        );
        expect(
          tester.widget<PrimaryButton>(find.byType(PrimaryButton)).onPressed,
          isNull,
        );

        await tester.pump(const Duration(seconds: 31));
        expect(
          find.text(AppStrings.resetPasswordRateLimited(30)),
          findsNothing,
        );
      });
    });
  }
}
