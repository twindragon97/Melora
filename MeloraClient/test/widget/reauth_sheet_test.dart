// M24a-4 C1a: hoja de reautenticación contra `POST /api/v1/auth/reauth`.
// Las respuestas pasan por `DioAuthRepository` real con un adaptador que
// devuelve `problem+json` con la forma que emite el servidor.
library;

import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/features/reauth/reauth_sheet.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

class _Adapter implements HttpClientAdapter {
  _Adapter(this.statusCode, this.body, {this.headers = const {}});

  final int statusCode;
  final Map<String, dynamic> body;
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
      jsonEncode(body),
      statusCode,
      headers: <String, List<String>>{
        Headers.contentTypeHeader: <String>['application/problem+json'],
        ...headers,
      },
    );
  }
}

Map<String, dynamic> _problem(int status, String code) => <String, dynamic>{
  'type': 'about:blank',
  'title': 'x',
  'status': status,
  'detail': 'x',
  'code': code,
  'request_id': 'req-1',
};

final Map<String, dynamic> _ok = <String, dynamic>{
  'reauthenticated_at': '2026-11-08T10:00:00Z',
  'fresh_for_seconds': 300,
};

class _Session extends SessionController {
  @override
  SessionState build() => const SessionState(
    phase: ConnectionPhase.authenticated,
    server: ServerInfo(
      serverName: 'Melora',
      url: 'http://melora.test',
      productId: 'melora',
      apiVersion: 'v1',
      minimumClientVersion: '1.0.0',
      authenticationRequired: true,
      serverVersion: '1.4.0',
      serverFeatures: <String>[],
    ),
    permissions: <Permission>{},
    rememberDevice: false,
    activeSessions: [],
  );
}

/// Resultado de la acción crítica de la prueba: `reauth_required` o éxito.
enum _Outcome { reauthRequired, done }

class _Harness {
  int calls = 0;
  _Outcome? result = _Outcome.reauthRequired;
  bool finished = false;
}

Future<_Harness> _pump(
  WidgetTester tester,
  MeloraShell shell,
  _Adapter adapter, {
  bool alwaysReauthRequired = false,
}) async {
  tester.view.physicalSize = shell == MeloraShell.mobile
      ? const Size(412, 900)
      : const Size(1400, 900);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final _Harness harness = _Harness();
  final Dio dio = Dio()..httpClientAdapter = adapter;
  final ProviderContainer container = ProviderContainer(
    overrides: [
      platformOverrideProvider.overrideWithValue(shell),
      sessionControllerProvider.overrideWith(_Session.new),
      authRepositoryProvider.overrideWithValue(DioAuthRepository(dio)),
    ],
  );
  addTearDown(container.dispose);
  await tester.pumpWidget(
    UncontrolledProviderScope(
      container: container,
      child: MaterialApp(
        theme: shell == MeloraShell.mobile
            ? MeloraTheme.mobile()
            : MeloraTheme.desktop(),
        home: Scaffold(
          body: Builder(
            builder: (BuildContext context) => TextButton(
              onPressed: () async {
                harness.result = await runWithRecentReauth<_Outcome>(
                  context,
                  () async {
                    harness.calls++;
                    // La primera vez el servidor pide reautenticar; tras la
                    // hoja, la acción sale.
                    return alwaysReauthRequired || harness.calls == 1
                        ? _Outcome.reauthRequired
                        : _Outcome.done;
                  },
                  needsReauth: (_Outcome r) => r == _Outcome.reauthRequired,
                );
                harness.finished = true;
              },
              child: const Text('Run action'),
            ),
          ),
        ),
      ),
    ),
  );
  await tester.tap(find.text('Run action'));
  await tester.pumpAndSettle();
  return harness;
}

Future<void> _continue(WidgetTester tester, String password) async {
  await tester.enterText(find.byType(TextField), password);
  await tester.tap(find.text(AppStrings.reauthContinue));
  await tester.pumpAndSettle();
}

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    group('hoja de reautenticación (${shell.name})', () {
      testWidgets('(a) éxito: reintenta la acción una vez y devuelve su '
          'resultado', (WidgetTester tester) async {
        final _Adapter adapter = _Adapter(200, _ok);
        final _Harness harness = await _pump(tester, shell, adapter);
        expect(find.text(AppStrings.reauthTitle), findsOneWidget);
        expect(find.text(AppStrings.reauthHint), findsOneWidget);
        expect(harness.calls, 1);

        await _continue(tester, ' pass word ');

        expect(adapter.requests, hasLength(1));
        expect(adapter.requests.single.path, endsWith('/api/v1/auth/reauth'));
        // Sin recortar.
        expect(adapter.requests.single.data, <String, dynamic>{
          'password': ' pass word ',
        });
        expect(harness.calls, 2);
        expect(harness.result, _Outcome.done);
        expect(find.text(AppStrings.reauthTitle), findsNothing);
      });

      testWidgets('(b) contraseña errónea: error bajo el campo, hoja abierta, '
          'sin reintento', (WidgetTester tester) async {
        final _Adapter adapter = _Adapter(
          403,
          _problem(403, 'auth.invalid_current_password'),
        );
        final _Harness harness = await _pump(tester, shell, adapter);

        await _continue(tester, 'wrong');

        expect(find.text(AppStrings.reauthWrongPassword), findsOneWidget);
        expect(find.text(AppStrings.reauthTitle), findsOneWidget);
        expect(harness.calls, 1);
        expect(harness.finished, isFalse);
        // Lo escrito se conserva.
        expect(
          tester.widget<TextField>(find.byType(TextField)).controller!.text,
          'wrong',
        );
        // Y el botón vuelve a estar disponible.
        expect(find.text(AppStrings.reauthContinue), findsOneWidget);
      });

      testWidgets('(c) Cancel: la acción no se reintenta y no hay error', (
        WidgetTester tester,
      ) async {
        final _Adapter adapter = _Adapter(200, _ok);
        final _Harness harness = await _pump(tester, shell, adapter);

        await tester.tap(find.text(AppStrings.cancel));
        await tester.pumpAndSettle();

        expect(harness.finished, isTrue);
        expect(harness.result, isNull);
        expect(harness.calls, 1);
        expect(adapter.requests, isEmpty);
        expect(find.text(AppStrings.reauthTitle), findsNothing);
        expect(find.text(AppStrings.reauthWrongPassword), findsNothing);
      });

      testWidgets('(d) 429: mensaje con la espera y la hoja sigue abierta', (
        WidgetTester tester,
      ) async {
        final _Adapter adapter = _Adapter(
          429,
          _problem(429, 'rate_limited'),
          headers: <String, List<String>>{
            'retry-after': <String>['42'],
          },
        );
        final _Harness harness = await _pump(tester, shell, adapter);

        await _continue(tester, 'whatever');

        expect(find.text(AppStrings.reauthRateLimited(42)), findsOneWidget);
        expect(find.text(AppStrings.reauthTitle), findsOneWidget);
        expect(harness.calls, 1);
      });

      testWidgets('Enter en el campo envía la contraseña', (
        WidgetTester tester,
      ) async {
        final _Adapter adapter = _Adapter(200, _ok);
        final _Harness harness = await _pump(tester, shell, adapter);

        await tester.enterText(find.byType(TextField), 'secret');
        await tester.testTextInput.receiveAction(TextInputAction.done);
        await tester.pumpAndSettle();

        expect(adapter.requests, hasLength(1));
        expect(harness.calls, 2);
        expect(harness.result, _Outcome.done);
      });

      testWidgets('Continue con el campo vacío: error bajo el campo y sin '
          'petición', (WidgetTester tester) async {
        final _Adapter adapter = _Adapter(200, _ok);
        final _Harness harness = await _pump(tester, shell, adapter);

        await tester.tap(find.text(AppStrings.reauthContinue));
        await tester.pumpAndSettle();

        expect(find.text(AppStrings.reauthEmptyPassword), findsOneWidget);
        expect(adapter.requests, isEmpty);
        expect(harness.calls, 1);
        expect(find.text(AppStrings.reauthTitle), findsOneWidget);

        // Escribir limpia el error.
        await tester.enterText(find.byType(TextField), 'a');
        await tester.pump();
        expect(find.text(AppStrings.reauthEmptyPassword), findsNothing);
      });

      testWidgets('si tras reautenticar la acción vuelve a pedir reauth, no '
          'hay bucle: 2 llamadas, 1 hoja, devuelve el segundo resultado', (
        WidgetTester tester,
      ) async {
        final _Adapter adapter = _Adapter(200, _ok);
        final _Harness harness = await _pump(
          tester,
          shell,
          adapter,
          alwaysReauthRequired: true,
        );

        await _continue(tester, 'pass');

        expect(harness.calls, 2);
        expect(adapter.requests, hasLength(1));
        expect(harness.finished, isTrue);
        expect(harness.result, _Outcome.reauthRequired);
        expect(find.text(AppStrings.reauthTitle), findsNothing);
      });

      testWidgets('503: mensaje persistente y se puede volver a intentar', (
        WidgetTester tester,
      ) async {
        final _Adapter adapter = _Adapter(503, _problem(503, 'unavailable'));
        final _Harness harness = await _pump(tester, shell, adapter);

        await _continue(tester, 'whatever');

        expect(find.text(AppStrings.reauthUnavailable), findsOneWidget);
        expect(find.text(AppStrings.reauthContinue), findsOneWidget);
        expect(harness.calls, 1);
      });
    });
  }
}
