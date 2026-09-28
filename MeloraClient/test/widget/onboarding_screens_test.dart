// Pruebas de `ConnectScreen` y `LoginScreen` (bloque B6a): las fases de
// conexión alcanzables por un handshake real (M2), la seguridad de la
// conexión (`D-48`), el botón "Scan QR code" deshabilitado y el flujo de
// login (validación, error de credenciales, éxito).
//
// `connect` habla con `HandshakeRepository`: todas estas pruebas le inyectan
// un doble (`FakeHandshakeRepository`, `test/support/`) y no dependen de que
// haya un servidor levantado.

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/routing/routes.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/api_error.dart';
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/data/api/handshake_repository.dart';
import 'package:melora_client/data/api/handshake_result.dart';
import 'package:melora_client/data/api/login_result.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/features/onboarding/connect_screen.dart';
import 'package:melora_client/features/onboarding/login_screen.dart';
import 'package:melora_client/mock/mock_users.dart' as mock_users;
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/ui/primary_button.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_auth_repository.dart';
import '../support/fake_handshake_repository.dart';
import '../support/fake_token_store.dart';

Future<HandshakeResult> _authRequiredHandler(String baseUrl) async {
  return HandshakeResult.success(buildHandshakeResponse());
}

ProviderContainer _buildContainer({
  Future<HandshakeResult> Function(String baseUrl)? handshakeHandler,
  LoginHandler? loginHandler,
  TokenStore? tokenStore,
}) {
  return ProviderContainer(
    overrides: [
      platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
      handshakeRepositoryProvider.overrideWithValue(
        FakeHandshakeRepository(handshakeHandler ?? _authRequiredHandler),
      ),
      authRepositoryProvider.overrideWithValue(
        FakeAuthRepository(
          loginHandler ?? alwaysReturning(const LoginInvalidCredentials()),
        ),
      ),
      // M4 paso 8: `signIn` con éxito persiste el refresh token en
      // `TokenStore`. Sin este doble, `testWidgets` enruta la llamada real
      // a `flutter_secure_storage` a un canal sin mock que no falla rápido
      // -- se queda sin resolver, y el spinner de `PrimaryButton` (ligado a
      // `_isSubmitting`) gira para siempre: es la causa de que
      // "credenciales correctas: avanza a la siguiente pantalla" dejara de
      // asentarse al añadir la persistencia real (M4 paso 8), no un fallo
      // de la pantalla ni de `SessionController`.
      tokenStoreProvider.overrideWithValue(tokenStore ?? FakeTokenStore()),
    ],
  );
}

Widget _wrapPlain(ProviderContainer container, Widget child) {
  return UncontrolledProviderScope(
    container: container,
    child: MaterialApp(theme: MeloraTheme.mobile(), home: child),
  );
}

GoRouter _buildRouter() {
  return GoRouter(
    initialLocation: Routes.login,
    routes: <RouteBase>[
      GoRoute(path: Routes.connect, builder: (_, _) => const ConnectScreen()),
      GoRoute(path: Routes.login, builder: (_, _) => const LoginScreen()),
      GoRoute(
        path: Routes.home,
        builder: (_, _) => const Scaffold(body: Text('HOME_REACHED')),
      ),
    ],
  );
}

Widget _wrapWithRouter(ProviderContainer container, GoRouter router) {
  return UncontrolledProviderScope(
    container: container,
    child: MaterialApp.router(
      theme: MeloraTheme.mobile(),
      routerConfig: router,
    ),
  );
}

Future<void> _enterUrlAndConnect(WidgetTester tester, String url) async {
  await tester.enterText(find.byType(TextField), url);
  // El botón solo se habilita cuando la URL escrita llega al árbol
  // reconstruido: sin este `pump`, `tap` golpea el botón deshabilitado
  // de antes de escribir y `connect` nunca se invoca.
  await tester.pump();
  await tester.tap(find.text(AppStrings.connectConnectButton));
}

void main() {
  group('ConnectScreen: fases', () {
    testWidgets('reposo (disconnected): botón dice Connect', (
      WidgetTester tester,
    ) async {
      final ProviderContainer container = _buildContainer();
      addTearDown(container.dispose);
      await tester.pumpWidget(_wrapPlain(container, const ConnectScreen()));

      expect(find.text(AppStrings.connectConnectButton), findsOneWidget);
    });

    testWidgets('comprobando (checking)', (WidgetTester tester) async {
      final Completer<HandshakeResult> completer = Completer<HandshakeResult>();
      final ProviderContainer container = _buildContainer(
        handshakeHandler: (_) => completer.future,
      );
      addTearDown(container.dispose);
      await tester.pumpWidget(_wrapPlain(container, const ConnectScreen()));

      await _enterUrlAndConnect(tester, 'https://music.melora.io');
      await tester.pump();

      expect(find.text(AppStrings.connectCheckingConnection), findsOneWidget);
      expect(find.text(AppStrings.connectConnectingButton), findsOneWidget);

      completer.complete(HandshakeResult.success(buildHandshakeResponse()));
      await tester.pumpAndSettle();
    });

    testWidgets('servidor encontrado (serverOk)', (WidgetTester tester) async {
      final ProviderContainer container = _buildContainer(
        handshakeHandler: (_) async => HandshakeResult.success(
          buildHandshakeResponse(authenticationRequired: false),
        ),
      );
      addTearDown(container.dispose);
      await tester.pumpWidget(_wrapPlain(container, const ConnectScreen()));

      await _enterUrlAndConnect(tester, 'https://music.melora.io');
      await tester.pumpAndSettle();

      expect(find.text(AppStrings.connectServerOk), findsOneWidget);
      expect(find.text(AppStrings.connectContinueButton), findsOneWidget);
    });

    testWidgets('requiere inicio de sesión (authRequired)', (
      WidgetTester tester,
    ) async {
      final ProviderContainer container = _buildContainer();
      addTearDown(container.dispose);
      await tester.pumpWidget(_wrapPlain(container, const ConnectScreen()));

      await _enterUrlAndConnect(tester, 'https://music.melora.io');
      await tester.pumpAndSettle();

      expect(find.text(AppStrings.connectAuthRequired), findsOneWidget);
      expect(find.text(AppStrings.connectContinueButton), findsOneWidget);
    });

    testWidgets('servidor incompatible (incompatible)', (
      WidgetTester tester,
    ) async {
      final ProviderContainer container = _buildContainer(
        handshakeHandler: (_) async => const HandshakeResult.failure(
          ApiError(code: 'client.too_old', status: 426),
        ),
      );
      addTearDown(container.dispose);
      await tester.pumpWidget(_wrapPlain(container, const ConnectScreen()));

      await _enterUrlAndConnect(tester, 'https://music.melora.io');
      await tester.pumpAndSettle();

      expect(find.text(AppStrings.connectIncompatibleServer), findsOneWidget);
      expect(find.text(AppStrings.connectTryAgainButton), findsOneWidget);
    });

    testWidgets('error de red (serverError)', (WidgetTester tester) async {
      final ProviderContainer container = _buildContainer(
        handshakeHandler: (_) async =>
            const HandshakeResult.failure(ApiError(code: kApiErrorCodeNetwork)),
      );
      addTearDown(container.dispose);
      await tester.pumpWidget(_wrapPlain(container, const ConnectScreen()));

      await _enterUrlAndConnect(tester, 'https://unreachable.example.com');
      await tester.pumpAndSettle();

      expect(find.text(AppStrings.connectNetworkError), findsOneWidget);
      expect(find.text(AppStrings.connectTryAgainButton), findsOneWidget);
    });
  });

  group('ConnectScreen: seguridad de la conexión (D-48)', () {
    late ProviderContainer container;

    setUp(() => container = _buildContainer());
    tearDown(() => container.dispose());

    testWidgets('HTTP local: se conecta pero avisa de que no está cifrado', (
      WidgetTester tester,
    ) async {
      await tester.pumpWidget(_wrapPlain(container, const ConnectScreen()));

      await _enterUrlAndConnect(tester, 'http://192.168.1.5:8080');
      await tester.pumpAndSettle();

      expect(
        find.text(AppStrings.connectInsecureLocalNetworkWarning),
        findsOneWidget,
      );
      expect(
        container.read(sessionControllerProvider).security,
        ConnectionSecurity.httpLocalUnencrypted,
      );
    });

    testWidgets(
      'HTTP remoto: se rechaza y no hay ninguna opción de continuar igualmente',
      (WidgetTester tester) async {
        await tester.pumpWidget(_wrapPlain(container, const ConnectScreen()));

        await _enterUrlAndConnect(tester, 'http://public.example.com');
        await tester.pump();

        expect(
          container.read(sessionControllerProvider).security,
          ConnectionSecurity.httpRemoteRejected,
        );
        expect(
          container.read(sessionControllerProvider).phase,
          ConnectionPhase.disconnected,
        );
        // Sigue en ConnectScreen: no hay botón "Continue" hacia login ni
        // ninguna forma de ignorar el rechazo.
        expect(find.text(AppStrings.connectConnectButton), findsOneWidget);
        expect(find.text(AppStrings.loginTitle), findsNothing);
      },
    );
  });

  group('ConnectScreen: Scan QR code', () {
    late ProviderContainer container;

    setUp(() => container = _buildContainer());
    tearDown(() => container.dispose());

    testWidgets(
      'está deshabilitado, muestra el motivo y no navega al pulsarlo',
      (WidgetTester tester) async {
        await tester.pumpWidget(_wrapPlain(container, const ConnectScreen()));

        expect(
          find.text(AppStrings.connectScanQrCodeDisabledHint),
          findsOneWidget,
        );

        await tester.tap(
          find.text(AppStrings.connectScanQrCode),
          warnIfMissed: false,
        );
        await tester.pump();

        expect(find.text(AppStrings.connectTitle), findsOneWidget);
      },
    );
  });

  group('LoginScreen', () {
    late ProviderContainer container;

    setUp(() async {
      container = _buildContainer();
      // Simula que ya se pasó por `connect` con la URL real del mock.
      await container
          .read(sessionControllerProvider.notifier)
          .connect(mock_users.currentServerInfo.url);
    });

    tearDown(() => container.dispose());

    testWidgets('campos vacíos: error de validación sin llamar al servidor', (
      WidgetTester tester,
    ) async {
      await tester.pumpWidget(_wrapWithRouter(container, _buildRouter()));

      await tester.tap(find.byType(PrimaryButton));
      await tester.pump();

      // El diseño tiene una única línea de error bajo los campos: primero se
      // pide el usuario y, cuando ya está, la contraseña.
      expect(find.text(AppStrings.loginUsernameRequired), findsOneWidget);
      expect(container.read(sessionControllerProvider).errorMessage, isNull);

      await tester.enterText(find.byType(TextField).at(0), 'joel');
      await tester.tap(find.byType(PrimaryButton));
      await tester.pump();

      expect(find.text(AppStrings.loginPasswordRequired), findsOneWidget);
      expect(container.read(sessionControllerProvider).errorMessage, isNull);
      expect(
        container.read(sessionControllerProvider).phase,
        ConnectionPhase.authRequired,
      );
    });

    testWidgets('credenciales incorrectas: muestra error, vacía la '
        'contraseña y no avanza', (WidgetTester tester) async {
      await tester.pumpWidget(_wrapWithRouter(container, _buildRouter()));

      await tester.enterText(find.byType(TextField).at(0), 'not-joel');
      await tester.enterText(find.byType(TextField).at(1), 'wrong-password');
      await tester.tap(find.byType(PrimaryButton));
      await tester.pump(const Duration(milliseconds: 600));

      expect(find.text(AppStrings.loginInvalidCredentials), findsOneWidget);
      expect(find.text('HOME_REACHED'), findsNothing);
      expect(
        container.read(sessionControllerProvider).phase,
        ConnectionPhase.authRequired,
      );
      // `docs/specifications/m3-login.md` §6.2: el campo de contraseña se
      // vacía tras un rechazo, el de usuario se mantiene.
      final TextField passwordField = tester.widget<TextField>(
        find.byType(TextField).at(1),
      );
      expect(passwordField.controller?.text, isEmpty);
      final TextField usernameField = tester.widget<TextField>(
        find.byType(TextField).at(0),
      );
      expect(usernameField.controller?.text, 'not-joel');
      // B7 (revisión M3): además de vaciarse, el campo de contraseña
      // conserva el foco -- antes solo se probaba que quedaba vacío.
      expect(passwordField.focusNode?.hasFocus, isTrue);
    });

    testWidgets('credenciales correctas: avanza a la siguiente pantalla', (
      WidgetTester tester,
    ) async {
      container.dispose();
      container = _buildContainer(
        loginHandler: alwaysReturning(LoginSuccess(buildLoginResponse())),
      );
      await container
          .read(sessionControllerProvider.notifier)
          .connect(mock_users.currentServerInfo.url);
      await tester.pumpWidget(_wrapWithRouter(container, _buildRouter()));

      await tester.enterText(find.byType(TextField).at(0), 'joel');
      await tester.enterText(find.byType(TextField).at(1), 'correct-password');
      await tester.tap(find.byType(PrimaryButton));
      await tester.pump(const Duration(milliseconds: 600));
      // Sin animaciones en bucle en esta ruta (ni en `LoginScreen` ni en la
      // pantalla de destino): `pumpAndSettle` solo agota la transición finita
      // de navegación de `go_router`.
      await tester.pumpAndSettle();

      expect(find.text('HOME_REACHED'), findsOneWidget);
      expect(
        container.read(sessionControllerProvider).phase,
        ConnectionPhase.authenticated,
      );
      // El token queda en memoria, en el estado -- nunca en disco (§6.3).
      expect(
        container.read(sessionControllerProvider).tokens?.accessToken,
        'test-access-token',
      );
    });

    testWidgets('límite de peticiones (429 rate_limited): mensaje con el '
        'Retry-After, sigue en la pantalla de login', (
      WidgetTester tester,
    ) async {
      container.dispose();
      container = _buildContainer(
        loginHandler: alwaysReturning(
          const LoginRateLimited(Duration(seconds: 7)),
        ),
      );
      await container
          .read(sessionControllerProvider.notifier)
          .connect(mock_users.currentServerInfo.url);
      await tester.pumpWidget(_wrapWithRouter(container, _buildRouter()));

      await tester.enterText(find.byType(TextField).at(0), 'joel');
      await tester.enterText(find.byType(TextField).at(1), 'whatever');
      await tester.tap(find.byType(PrimaryButton));
      await tester.pump(const Duration(milliseconds: 600));

      expect(find.text(AppStrings.loginRateLimitedMessage(7)), findsOneWidget);
      expect(find.text('HOME_REACHED'), findsNothing);
      expect(
        container.read(sessionControllerProvider).phase,
        ConnectionPhase.authRequired,
      );
    });

    testWidgets('servidor caído o sin red: mensaje de error, no saca de la '
        'pantalla de login (distinto de M2, §6.2)', (
      WidgetTester tester,
    ) async {
      container.dispose();
      container = _buildContainer(
        loginHandler: alwaysReturning(const LoginUnreachable()),
      );
      await container
          .read(sessionControllerProvider.notifier)
          .connect(mock_users.currentServerInfo.url);
      await tester.pumpWidget(_wrapWithRouter(container, _buildRouter()));

      await tester.enterText(find.byType(TextField).at(0), 'joel');
      await tester.enterText(find.byType(TextField).at(1), 'whatever');
      await tester.tap(find.byType(PrimaryButton));
      await tester.pump(const Duration(milliseconds: 600));

      expect(find.text(AppStrings.loginServerUnreachable), findsOneWidget);
      expect(find.text('HOME_REACHED'), findsNothing);
      expect(
        container.read(sessionControllerProvider).phase,
        ConnectionPhase.authRequired,
      );
    });

    testWidgets(
      'B7 (revisión M3): un segundo toque mientras se envía se ignora '
      '(freno de reentrada de §6.2, el que protege los 5 intentos por '
      'minuto)',
      (WidgetTester tester) async {
        int loginCalls = 0;
        final Completer<LoginResult> pendingLogin = Completer<LoginResult>();
        container.dispose();
        container = _buildContainer(
          loginHandler:
              ({
                required String baseUrl,
                required String username,
                required String password,
                required bool rememberDevice,
                String? deviceName,
                String? platform,
                String? deviceId,
              }) {
                loginCalls++;
                return pendingLogin.future;
              },
        );
        await container
            .read(sessionControllerProvider.notifier)
            .connect(mock_users.currentServerInfo.url);
        await tester.pumpWidget(_wrapWithRouter(container, _buildRouter()));

        await tester.enterText(find.byType(TextField).at(0), 'joel');
        await tester.enterText(find.byType(TextField).at(1), 'whatever');
        await tester.tap(find.byType(PrimaryButton));
        await tester.pump();
        // El envío sigue pendiente (`pendingLogin` no se ha completado):
        // un segundo toque en esta ventana no debe disparar una segunda
        // llamada al repositorio.
        await tester.tap(find.byType(PrimaryButton), warnIfMissed: false);
        await tester.pump();

        expect(loginCalls, 1);

        pendingLogin.complete(const LoginInvalidCredentials());
        await tester.pump(const Duration(milliseconds: 600));
      },
    );

    testWidgets('B7 (revisión M3): 426 client.too_old durante el login pasa a '
        'incompatible, sin arrastrar ningún mensaje de credenciales', (
      WidgetTester tester,
    ) async {
      container.dispose();
      container = _buildContainer(
        loginHandler: alwaysReturning(const LoginClientTooOld('2.0.0')),
      );
      await container
          .read(sessionControllerProvider.notifier)
          .connect(mock_users.currentServerInfo.url);
      await tester.pumpWidget(_wrapWithRouter(container, _buildRouter()));

      await tester.enterText(find.byType(TextField).at(0), 'joel');
      await tester.enterText(find.byType(TextField).at(1), 'whatever');
      await tester.tap(find.byType(PrimaryButton));
      await tester.pump(const Duration(milliseconds: 600));

      expect(find.text('HOME_REACHED'), findsNothing);
      expect(
        container.read(sessionControllerProvider).phase,
        ConnectionPhase.incompatible,
      );
      expect(container.read(sessionControllerProvider).errorMessage, isNull);
    });
  });
}
