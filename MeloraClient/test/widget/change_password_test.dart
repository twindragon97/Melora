// M24a-1a C1: «Change password» contra `POST /api/v1/me/password`.
// Las respuestas pasan por `DioAuthRepository` real con un adaptador que
// devuelve `problem+json` con la forma que emite el servidor, no por objetos
// de resultado construidos a mano.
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
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/data/api/session_list_response.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/features/settings/settings_screen.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

class _Adapter implements HttpClientAdapter {
  _Adapter(this.statusCode, this.body);

  final int statusCode;
  final Map<String, dynamic>? body;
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
  int signOuts = 0;

  /// Lo que el servidor devolvería ahora a `GET /me/sessions`, con la forma
  /// que emite (`SessionListResponse.fromJson`). La prueba lo cambia justo
  /// antes de guardar para simular la revocación de las otras sesiones.
  List<Map<String, dynamic>> serverItems = const <Map<String, dynamic>>[];

  Session _fromServer(SessionListItemResponse item) => Session(
    id: item.id,
    user: _user,
    deviceName: item.deviceName,
    platform: item.platform,
    createdAt: item.createdAt,
    lastSeenAt: item.lastSeenAt,
    isCurrent: item.isCurrent,
    rememberDevice: item.rememberDevice,
  );

  static final User _user = User(
    id: 'user-a',
    username: 'a',
    displayName: 'A',
    email: 'a@melora.test',
    role: Role.listener,
    permissions: const <Permission>{},
    avatarArtworkId: null,
    memberSince: DateTime.utc(2026),
    trackCount: 0,
  );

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
      email: 'a@melora.test',
      role: Role.listener,
      permissions: const <Permission>{},
      avatarArtworkId: null,
      memberSince: DateTime.utc(2026),
      trackCount: 0,
    ),
    permissions: const <Permission>{},
    rememberDevice: false,
    activeSessions: const <Session>[],
  );

  @override
  Future<void> refreshActiveSessions() async {
    state = state.copyWith(
      activeSessions: SessionListResponse.fromJson(<String, dynamic>{
        'items': serverItems,
      }).items.map(_fromServer).toList(),
    );
  }

  @override
  Future<void> signOut() async => signOuts++;
}

const String _policyMessage =
    'La contraseña debe tener al menos 10 caracteres.';

Map<String, dynamic> _sessionJson(String id, String device, bool isCurrent) =>
    <String, dynamic>{
      'id': id,
      'device_name': device,
      'platform': 'android',
      'created_at': '2026-11-01T10:00:00Z',
      'last_seen_at': '2026-11-07T10:00:00Z',
      'remember_device': false,
      'is_current': isCurrent,
    };

Future<(_Session, ProviderContainer)> _pump(
  WidgetTester tester,
  MeloraShell shell,
  _Adapter adapter, {
  List<Map<String, dynamic>> serverItems = const <Map<String, dynamic>>[],
}) async {
  tester.view.physicalSize = shell == MeloraShell.mobile
      ? const Size(412, 2000)
      : const Size(1400, 2000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final _Session session = _Session()..serverItems = serverItems;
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
  await tester.tap(find.text(AppStrings.accountChangePassword));
  await tester.pumpAndSettle();
  return (session, container);
}

Future<void> _fill(
  WidgetTester tester, {
  String current = 'old-password',
  String next = 'brand-new-password',
  String? confirm,
}) async {
  final Finder fields = find.byType(TextField);
  await tester.enterText(fields.at(0), current);
  await tester.enterText(fields.at(1), next);
  await tester.enterText(fields.at(2), confirm ?? next);
}

Future<void> _save(WidgetTester tester) async {
  await tester.tap(find.text(AppStrings.changePasswordSave));
  await tester.pumpAndSettle();
}

void main() {
  for (final (String name, MeloraShell shell) in <(String, MeloraShell)>[
    ('móvil', MeloraShell.mobile),
    ('escritorio', MeloraShell.desktop),
  ]) {
    group(name, () {
      testWidgets('la actual errónea (403): error bajo el campo, sin cierre', (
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
        expect(
          adapter.requests.single.uri.toString(),
          'http://melora.test/api/v1/me/password',
        );
        expect(adapter.requests.single.data, <String, dynamic>{
          'current_password': 'old-password',
          'new_password': 'brand-new-password',
        });
        expect(
          find.text(AppStrings.changePasswordWrongCurrent),
          findsOneWidget,
        );
        expect(session.signOuts, 0);
        expect(
          container.read(sessionControllerProvider).phase,
          ConnectionPhase.authenticated,
        );
        // El formulario sigue ahí y se puede reintentar.
        expect(find.text(AppStrings.changePasswordSave), findsOneWidget);
      });

      testWidgets(
        'política (400): texto propio en inglés, no el del servidor',
        (WidgetTester tester) async {
          final _Adapter adapter = _Adapter(
            400,
            _problem(400, 'auth.password_policy', _policyMessage),
          );
          await _pump(tester, shell, adapter);
          await _fill(tester, next: 'short', confirm: 'short');
          await _save(tester);

          expect(find.text(AppStrings.changePasswordPolicy), findsOneWidget);
          expect(find.text(_policyMessage), findsNothing);
          expect(find.text(AppStrings.changePasswordHint), findsNothing);
        },
      );

      testWidgets('429: mensaje de espera, formulario abierto', (
        WidgetTester tester,
      ) async {
        final _Adapter adapter = _Adapter(
          429,
          _problem(429, 'rate_limited', 'Demasiados intentos.'),
        );
        await _pump(tester, shell, adapter);
        await _fill(tester);
        await _save(tester);

        expect(find.text(AppStrings.changePasswordRateLimited), findsOneWidget);
      });

      testWidgets('la confirmación no coincide: no hay petición', (
        WidgetTester tester,
      ) async {
        final _Adapter adapter = _Adapter(204, null);
        await _pump(tester, shell, adapter);
        await _fill(tester, confirm: 'otra-distinta');
        await _save(tester);

        expect(adapter.requests, isEmpty);
        expect(find.text(AppStrings.changePasswordMismatch), findsOneWidget);
      });

      testWidgets('éxito (204): aviso y se cierra', (
        WidgetTester tester,
      ) async {
        final _Adapter adapter = _Adapter(204, null);
        final (_Session session, ProviderContainer container) = await _pump(
          tester,
          shell,
          adapter,
        );
        await _fill(tester);
        await _save(tester);

        expect(adapter.requests, hasLength(1));
        expect(
          container.read(toastControllerProvider).message,
          AppStrings.changePasswordDone,
        );
        expect(find.text(AppStrings.changePasswordSave), findsNothing);
        expect(find.text(AppStrings.changePasswordCurrent), findsNothing);
        expect(session.signOuts, 0);
      });

      testWidgets('éxito: las sesiones revocadas desaparecen de la lista '
          'sin salir de Account', (WidgetTester tester) async {
        final _Adapter adapter = _Adapter(204, null);
        final (_Session session, _) = await _pump(
          tester,
          shell,
          adapter,
          serverItems: <Map<String, dynamic>>[
            _sessionJson('s-current', 'Pixel actual', true),
            _sessionJson('s-other', 'Portatil viejo', false),
          ],
        );
        // Al entrar a Account la lista ya se refrescó (initState).
        await _fill(tester);
        // El servidor revoca la otra sesión al aceptar el cambio.
        session.serverItems = <Map<String, dynamic>>[
          _sessionJson('s-current', 'Pixel actual', true),
        ];
        await _save(tester);

        expect(find.text(AppStrings.changePasswordCurrent), findsNothing);
        expect(find.text('Pixel actual'), findsOneWidget);
        expect(find.text('Portatil viejo'), findsNothing);
      });
    });
  }
}
