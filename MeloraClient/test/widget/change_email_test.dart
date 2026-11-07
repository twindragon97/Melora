// M24a-1b C2: «Change email» contra `PATCH /api/v1/me/email`.
// Las respuestas pasan por `DioAuthRepository` real con un adaptador que
// devuelve `problem+json` con la forma que emite el servidor.
library;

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
import 'package:melora_client/app/theme/app_colors.dart';
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/data/api/refresh_response.dart';
import 'package:melora_client/data/api/session_interceptor.dart';
import 'package:melora_client/data/api/change_email_result.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/features/settings/settings_screen.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

class _Adapter implements HttpClientAdapter {
  _Adapter(this.statusCode, this.body, {this.gate});

  final int statusCode;
  final Map<String, dynamic>? body;

  /// Si se da, la respuesta espera a que se complete (petición en vuelo).
  final Completer<void>? gate;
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
    await gate?.future;
    return ResponseBody.fromString(
      body == null ? '' : jsonEncode(body),
      statusCode,
      headers: <String, List<String>>{
        if (body != null)
          Headers.contentTypeHeader: <String>['application/problem+json'],
      },
    );
  }
}

/// La forma de `problem_response` del servidor.
Map<String, dynamic> _problem(int status, String code, String detail) =>
    <String, dynamic>{
      'type': 'about:blank',
      'title': 'x',
      'status': status,
      'detail': detail,
      'code': code,
      'request_id': 'req-1',
    };

class _Session extends SessionController {
  _Session(this.initialEmail);

  final String initialEmail;
  int signOuts = 0;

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
      id: 'user-a',
      username: 'a',
      displayName: 'A',
      email: initialEmail,
      role: Role.listener,
      permissions: const <Permission>{},
      avatarArtworkId: null,
      memberSince: DateTime.utc(2026),
      trackCount: 0,
    ),
    permissions: const <Permission>{},
    rememberDevice: false,
    activeSessions: const [],
  );

  @override
  Future<void> refreshActiveSessions() async {}

  @override
  Future<void> signOut() async => signOuts++;
}

Future<(_Session, ProviderContainer)> _pump(
  WidgetTester tester,
  MeloraShell shell,
  _Adapter adapter, {
  String email = 'a@melora.test',
  bool openChangeEmail = true,
}) async {
  tester.view.physicalSize = shell == MeloraShell.mobile
      ? const Size(412, 2000)
      : const Size(1400, 2000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final _Session session = _Session(email);
  final Dio dio = Dio()..httpClientAdapter = adapter;
  final GoRouter router = GoRouter(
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
      sessionControllerProvider.overrideWith(() => session),
      authRepositoryProvider.overrideWithValue(DioAuthRepository(dio)),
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
  if (openChangeEmail) {
    await tester.tap(find.text(AppStrings.editProfileEmail));
    await tester.pumpAndSettle();
  }
  return (session, container);
}

Future<void> _fill(
  WidgetTester tester, {
  String email = 'new@example.org',
  String password = 'old-password',
}) async {
  final Finder fields = find.byType(TextField);
  await tester.enterText(fields.at(0), email);
  await tester.enterText(fields.at(1), password);
}

Future<void> _save(WidgetTester tester) async {
  await tester.tap(find.text(AppStrings.changeEmailSave));
  await tester.pumpAndSettle();
}

class _RecordingAuthenticator implements SessionAuthenticator {
  int sessionEndedCalls = 0;

  @override
  String? get accessToken => 'access-token';

  @override
  Future<String?> currentRefreshToken() async => 'refresh-token';

  @override
  Future<void> onTokensRefreshed(RefreshResponse tokens) async {}

  @override
  Future<void> onSessionEnded() async => sessionEndedCalls++;

  @override
  Future<void> onAccountDisabled() async => sessionEndedCalls++;
}

/// Un `Dio` con el `SessionInterceptor` real: la `_Session` falsa de arriba no
/// tiene ninguno, así que `signOuts == 0` allí se cumpliría con cualquier código.
Future<(_Adapter, _RecordingAuthenticator)> _changeEmailThroughInterceptor(
  int status,
  String code,
) async {
  final _Adapter adapter = _Adapter(status, _problem(status, code, 'x'));
  final _RecordingAuthenticator authenticator = _RecordingAuthenticator();
  final Dio dio = Dio()..httpClientAdapter = adapter;
  final DioAuthRepository repository = DioAuthRepository(dio);
  dio.interceptors.add(
    SessionInterceptor(
      dio: dio,
      authenticator: authenticator,
      authRepository: repository,
      currentServerUrl: () => 'http://melora.test',
    ),
  );
  await repository.changeEmail(
    baseUrl: 'http://melora.test',
    currentPassword: 'pw',
    email: 'x@y.z',
  );
  return (adapter, authenticator);
}

void main() {
  test('interceptor real: 403 invalid_current_password no cierra la sesión '
      'ni refresca', () async {
    final (_Adapter adapter, _RecordingAuthenticator auth) =
        await _changeEmailThroughInterceptor(
          403,
          'auth.invalid_current_password',
        );
    expect(auth.sessionEndedCalls, 0);
    expect(adapter.requests, hasLength(1));
    expect(adapter.requests.single.path, isNot(contains('/auth/refresh')));
  });

  test('interceptor real (control): un 401 sí cierra la sesión', () async {
    final (_Adapter adapter, _RecordingAuthenticator auth) =
        await _changeEmailThroughInterceptor(401, 'auth.session_revoked');
    expect(auth.sessionEndedCalls, 1);
    expect(adapter.requests, hasLength(1));
  });

  testWidgets('escritorio: cabecera «rol · host» y «Change» en texto azul', (
    WidgetTester tester,
  ) async {
    await _pump(
      tester,
      MeloraShell.desktop,
      _Adapter(204, null),
      openChangeEmail: false,
    );
    expect(
      find.text('${AppStrings.roleLabel(Role.listener)} · melora.test'),
      findsOneWidget,
    );
    final Finder change = find.text(AppStrings.accountEmailChangePill);
    expect(tester.widget<Text>(change).style?.color, AppColors.blueLight);
    final Container nearest = tester.widget<Container>(
      find.ancestor(of: change, matching: find.byType(Container)).first,
    );
    final Decoration? decoration = nearest.decoration;
    expect(
      decoration is BoxDecoration && decoration.borderRadius != null,
      isFalse,
      reason: 'en escritorio no hay píldora',
    );
  });

  testWidgets('móvil: sólo el rol en la cabecera y «Change» sigue en píldora', (
    WidgetTester tester,
  ) async {
    await _pump(
      tester,
      MeloraShell.mobile,
      _Adapter(204, null),
      openChangeEmail: false,
    );
    expect(find.text(AppStrings.roleLabel(Role.listener)), findsOneWidget);
    expect(find.textContaining(' · '), findsNothing);
    final Finder change = find.text(AppStrings.accountEmailChangePill);
    final Container pill = tester.widget<Container>(
      find.ancestor(of: change, matching: find.byType(Container)).first,
    );
    expect(
      (pill.decoration! as BoxDecoration).borderRadius,
      BorderRadius.circular(99),
    );
    expect(tester.widget<Text>(change).style?.color, AppColors.textSecondary);
  });

  test('repositorio: cada código del servidor llega a su resultado', () async {
    final Map<(int, String), Type> cases = <(int, String), Type>{
      (400, 'users.email_invalid'): ChangeEmailInvalid,
      (403, 'auth.invalid_current_password'): ChangeEmailWrongPassword,
      (409, 'users.email_taken'): ChangeEmailTaken,
      (429, 'rate_limited'): ChangeEmailRateLimited,
      (503, 'unavailable'): ChangeEmailUnavailable,
      (500, 'internal'): ChangeEmailFailure,
    };
    for (final MapEntry<(int, String), Type> entry in cases.entries) {
      final _Adapter adapter = _Adapter(
        entry.key.$1,
        _problem(entry.key.$1, entry.key.$2, 'detalle'),
      );
      final ChangeEmailResult result =
          await DioAuthRepository(
            Dio()..httpClientAdapter = adapter,
          ).changeEmail(
            baseUrl: 'http://melora.test/',
            currentPassword: 'pw',
            email: 'x@y.z',
          );
      expect(result.runtimeType, entry.value, reason: '${entry.key}');
      expect(adapter.requests.single.method, 'PATCH');
      expect(
        adapter.requests.single.uri.toString(),
        'http://melora.test/api/v1/me/email',
      );
    }
    final _Adapter ok = _Adapter(204, null);
    final ChangeEmailResult success =
        await DioAuthRepository(Dio()..httpClientAdapter = ok).changeEmail(
          baseUrl: 'http://melora.test',
          currentPassword: 'pw',
          email: null,
        );
    expect(success, isA<ChangeEmailSuccess>());
    expect(ok.requests.single.data, <String, dynamic>{
      'current_password': 'pw',
      'email': null,
    });
  });

  for (final (String name, MeloraShell shell) in <(String, MeloraShell)>[
    ('móvil', MeloraShell.mobile),
    ('escritorio', MeloraShell.desktop),
  ]) {
    group(name, () {
      testWidgets('403: error bajo el campo y aviso persistente, nada cambia', (
        WidgetTester tester,
      ) async {
        final _Adapter adapter = _Adapter(
          403,
          _problem(
            403,
            'auth.invalid_current_password',
            'La contraseña actual no es correcta.',
          ),
        );
        final (_Session session, ProviderContainer container) = await _pump(
          tester,
          shell,
          adapter,
        );
        await _fill(tester);
        await _save(tester);

        expect(adapter.requests, hasLength(1));
        expect(adapter.requests.single.data, <String, dynamic>{
          'current_password': 'old-password',
          'email': 'new@example.org',
        });
        expect(find.text(AppStrings.changeEmailWrongPassword), findsOneWidget);
        expect(find.text(AppStrings.changeEmailNotChanged), findsOneWidget);
        // El aviso no es un toast que se va: sigue ahí pasado un buen rato.
        await tester.pump(const Duration(seconds: 30));
        expect(find.text(AppStrings.changeEmailNotChanged), findsOneWidget);
        expect(session.signOuts, 0);
        expect(
          container.read(sessionControllerProvider).user?.email,
          'a@melora.test',
        );
        expect(find.text(AppStrings.changeEmailSave), findsOneWidget);
      });

      testWidgets('cerrar la hoja con la petición en vuelo no pierde el cambio', (
        WidgetTester tester,
      ) async {
        final Completer<void> gate = Completer<void>();
        final _Adapter adapter = _Adapter(204, null, gate: gate);
        final (_, ProviderContainer container) = await _pump(
          tester,
          shell,
          adapter,
        );
        await _fill(tester);
        await tester.tap(find.text(AppStrings.changeEmailSave));
        await tester.pump(const Duration(milliseconds: 100));
        expect(adapter.requests, hasLength(1));

        Navigator.of(tester.element(find.byType(TextField).first)).pop();
        await tester.pumpAndSettle();
        expect(find.text(AppStrings.changeEmailSave), findsNothing);

        gate.complete();
        await tester.pumpAndSettle();

        expect(
          container.read(sessionControllerProvider).user?.email,
          'new@example.org',
        );
        expect(
          container.read(toastControllerProvider).message,
          AppStrings.changeEmailDone,
        );
      });

      testWidgets('cerrar la hoja y fallar: el error no es silencioso', (
        WidgetTester tester,
      ) async {
        final Completer<void> gate = Completer<void>();
        final _Adapter adapter = _Adapter(
          403,
          _problem(403, 'auth.invalid_current_password', 'x'),
          gate: gate,
        );
        final (_, ProviderContainer container) = await _pump(
          tester,
          shell,
          adapter,
        );
        await _fill(tester);
        await tester.tap(find.text(AppStrings.changeEmailSave));
        await tester.pump(const Duration(milliseconds: 100));
        expect(adapter.requests, hasLength(1));
        Navigator.of(tester.element(find.byType(TextField).first)).pop();
        await tester.pumpAndSettle();
        gate.complete();
        await tester.pumpAndSettle();

        expect(
          container.read(sessionControllerProvider).user?.email,
          'a@melora.test',
        );
        expect(
          container.read(toastControllerProvider).message,
          AppStrings.changeEmailNotChanged,
        );
      });

      testWidgets('409: el correo ya está en uso, bajo el campo del correo', (
        WidgetTester tester,
      ) async {
        final _Adapter adapter = _Adapter(
          409,
          _problem(409, 'users.email_taken', 'Ya existe.'),
        );
        final (_, ProviderContainer container) = await _pump(
          tester,
          shell,
          adapter,
        );
        await _fill(tester);
        await _save(tester);

        expect(find.text(AppStrings.changeEmailTaken), findsOneWidget);
        expect(find.text('Ya existe.'), findsNothing);
        expect(
          container.read(sessionControllerProvider).user?.email,
          'a@melora.test',
        );
      });

      testWidgets('429: aviso de espera y el formulario sigue abierto', (
        WidgetTester tester,
      ) async {
        final _Adapter adapter = _Adapter(
          429,
          _problem(429, 'rate_limited', 'Demasiados intentos.'),
        );
        await _pump(tester, shell, adapter);
        await _fill(tester);
        await _save(tester);

        expect(find.text(AppStrings.changeEmailRateLimited), findsOneWidget);
        expect(find.text(AppStrings.changeEmailSave), findsOneWidget);
      });

      testWidgets('sin contraseña: no hay petición', (
        WidgetTester tester,
      ) async {
        final _Adapter adapter = _Adapter(204, null);
        await _pump(tester, shell, adapter);
        await _fill(tester, password: '');
        await _save(tester);

        expect(adapter.requests, isEmpty);
        expect(
          find.text(AppStrings.changeEmailPasswordRequired),
          findsOneWidget,
        );
      });

      testWidgets('éxito (204): la fila Email muestra el valor nuevo', (
        WidgetTester tester,
      ) async {
        final _Adapter adapter = _Adapter(204, null);
        final (_, ProviderContainer container) = await _pump(
          tester,
          shell,
          adapter,
        );
        await _fill(tester);
        await _save(tester);

        expect(
          container.read(toastControllerProvider).message,
          AppStrings.changeEmailDone,
        );
        expect(find.text(AppStrings.changeEmailSave), findsNothing);
        // En el sitio, sin salir de Account.
        expect(find.text('new@example.org'), findsOneWidget);
        expect(find.text('a@melora.test'), findsNothing);
      });

      testWidgets('vaciar el correo lo quita: se envía null y la fila ofrece '
          'añadirlo', (WidgetTester tester) async {
        final _Adapter adapter = _Adapter(204, null);
        await _pump(tester, shell, adapter);
        await _fill(tester, email: '');
        await _save(tester);

        expect(adapter.requests.single.data, <String, dynamic>{
          'current_password': 'old-password',
          'email': null,
        });
        expect(find.text('a@melora.test'), findsNothing);
        expect(find.text(AppStrings.accountAddEmail), findsOneWidget);
      });

      testWidgets('sin correo la fila dice «Add email»', (
        WidgetTester tester,
      ) async {
        await _pump(tester, shell, _Adapter(204, null), email: '');
        expect(find.text(AppStrings.accountAddEmail), findsWidgets);
      });
    });
  }
}
