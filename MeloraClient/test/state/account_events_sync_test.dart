// M24a-2 C3: el cliente reacciona a `account.*` y `session.revoked`
// (`docs/specifications/m24a-users.md` §3.4 C3, ADR-0039 §7). Controlador,
// interceptor y repositorio reales; el servidor es el del arnés de sesión y los
// eventos llevan el sobre que emite el servidor.

import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/data/api/realtime_channel.dart';
import 'package:melora_client/data/api/realtime_events.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/state/account_events_sync.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/realtime_fakes.dart' show ManualRealtimeScheduler;
import '../support/session_harness.dart';

class _PumpChannel extends RealtimeChannelController {
  static StreamController<RealtimeEvent> pump =
      StreamController<RealtimeEvent>.broadcast();

  @override
  Stream<RealtimeEvent> get events => pump.stream;

  @override
  RealtimeConnectionState build() => const RealtimeOpen();
}

RealtimeEvent _frame(String name, Map<String, Object?> data) {
  final String envelope = jsonEncode(<String, Object?>{
    'v': 1,
    'type': name,
    'ts': '2026-11-07T10:00:00Z',
    'data': data,
  });
  return parseRealtimeEvent(name, envelope)!;
}

Future<void> _settle() async {
  for (int i = 0; i < 30; i++) {
    await Future<void>.delayed(Duration.zero);
  }
}

ResponseBody _problem401(String code) => ResponseBody.fromString(
  jsonEncode(<String, dynamic>{
    'type': 'about:blank',
    'title': 'unauthorized',
    'status': 401,
    'detail': 'irrelevant',
    'code': code,
    'request_id': 'req-test',
  }),
  401,
  headers: <String, List<String>>{
    Headers.contentTypeHeader: <String>['application/problem+json'],
  },
);

ResponseBody _bootstrap(String role, List<String> permissions) =>
    jsonBody(<String, dynamic>{
      'user': <String, dynamic>{
        'id': 'user-ana',
        'username': 'ana',
        'display_name': 'ana',
        'email': 'ana@example.test',
        'role': role,
        'created_at': '2026-01-01T00:00:00Z',
      },
      'permissions': permissions,
      'permissions_version': 2,
      'server_features': <String>[],
    });

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late SessionHarness harness;

  setUp(() {
    _PumpChannel.pump = StreamController<RealtimeEvent>.broadcast();
    harness = SessionHarness(channelFactory: _PumpChannel.new);
    harness.container.listen(accountEventsSyncProvider, (_, _) {});
  });

  tearDown(() {
    harness.dispose();
    unawaited(_PumpChannel.pump.close());
  });

  Future<void> signIn() async {
    await harness.signIn('ana');
    await _settle();
    expect(harness.state.phase, ConnectionPhase.authenticated);
  }

  test(
    'permissions_changed relee el bootstrap y aparece Administration',
    () async {
      await signIn();
      expect(harness.state.permissions, isNot(contains(Permission.usersRead)));
      final int before = harness.requestsTo('/me/bootstrap').length;
      harness.onRequest = (RequestOptions options) =>
          options.uri.path.endsWith('/me/bootstrap')
          ? _bootstrap('admin', <String>['users.read'])
          : null;

      _PumpChannel.pump.add(
        _frame('account.permissions_changed', <String, Object?>{
          'permissions_version': 2,
        }),
      );
      await _settle();

      expect(harness.requestsTo('/me/bootstrap').length, before + 1);
      expect(harness.state.permissions, contains(Permission.usersRead));
      expect(harness.state.user!.permissions, contains(Permission.usersRead));
      expect(harness.state.user!.role, Role.admin);

      // Y desaparece al revocarlo, sin reiniciar.
      harness.onRequest = (RequestOptions options) =>
          options.uri.path.endsWith('/me/bootstrap')
          ? _bootstrap('listener', <String>[])
          : null;
      _PumpChannel.pump.add(
        _frame('account.permissions_changed', <String, Object?>{
          'permissions_version': 3,
        }),
      );
      await _settle();
      expect(harness.state.permissions, isEmpty);
      expect(harness.state.user!.role, Role.listener);
      expect(harness.state.phase, ConnectionPhase.authenticated);
    },
  );

  test('un cierre session_invalid con la sesión viva también relee', () async {
    await signIn();
    final int before = harness.requestsTo('/me/bootstrap').length;
    harness.onRequest = (RequestOptions options) =>
        options.uri.path.endsWith('/me/bootstrap')
        ? _bootstrap('admin', <String>['users.read'])
        : null;

    _PumpChannel.pump.add(
      _frame('reauthorize_required', <String, Object?>{
        'reason': 'session_invalid',
      }),
    );
    await _settle();

    expect(harness.requestsTo('/me/bootstrap').length, before + 1);
    expect(harness.state.permissions, contains(Permission.usersRead));
  });

  test(
    'account.status_changed disabled vuelve a Authentication required',
    () async {
      await signIn();
      harness.onRequest = (RequestOptions options) =>
          options.uri.path.endsWith('/me/bootstrap')
          ? _problem401('auth.session_revoked')
          : null;

      _PumpChannel.pump.add(
        _frame('account.status_changed', <String, Object?>{
          'status': 'disabled',
        }),
      );
      await _settle();

      expect(harness.state.phase, ConnectionPhase.authRequired);
      expect(harness.state.user, isNull);
      expect(harness.state.tokens, isNull);
      expect(harness.state.errorMessage, AppStrings.loginAccountDisabled);
    },
  );

  test(
    'el evento de desactivación y el 401 que le sigue: gana el texto del evento',
    () async {
      await signIn();
      harness.onRequest = (RequestOptions options) =>
          options.uri.path.endsWith('/me/bootstrap')
          ? _problem401('auth.session_revoked')
          : null;

      _PumpChannel.pump
        ..add(
          _frame('account.status_changed', <String, Object?>{
            'status': 'disabled',
          }),
        )
        ..add(
          _frame('reauthorize_required', <String, Object?>{
            'reason': 'session_invalid',
          }),
        );
      await _settle();

      expect(harness.state.phase, ConnectionPhase.authRequired);
      expect(harness.state.errorMessage, AppStrings.loginAccountDisabled);
    },
  );

  test(
    'C3b: 401 auth.account_disabled en una petición: texto de cuenta desactivada, sin refresco',
    () async {
      await signIn();
      final int refreshesBefore = harness.requestsTo('/auth/refresh').length;
      harness.onRequest = (RequestOptions options) =>
          options.uri.path.endsWith('/me/bootstrap')
          ? _problem401('auth.account_disabled')
          : null;

      await harness.controller.reloadPermissions();
      await _settle();

      expect(harness.state.phase, ConnectionPhase.authRequired);
      expect(harness.state.errorMessage, AppStrings.loginAccountDisabled);
      expect(harness.requestsTo('/auth/refresh').length, refreshesBefore);
    },
  );

  test(
    'C3b: 401 auth.account_disabled en el refresh: texto de cuenta desactivada',
    () async {
      await signIn();
      harness.onRequest = (RequestOptions options) =>
          options.uri.path.endsWith('/auth/refresh')
          ? _problem401('auth.account_disabled')
          : null;

      await harness.controller.refreshAccessToken();
      await _settle();

      expect(harness.requestsTo('/auth/refresh').length, 1);
      expect(harness.state.phase, ConnectionPhase.authRequired);
      expect(harness.state.errorMessage, AppStrings.loginAccountDisabled);
    },
  );

  test(
    'C3b: 401 auth.session_revoked en una petición sigue con el texto genérico',
    () async {
      await signIn();
      harness.onRequest = (RequestOptions options) =>
          options.uri.path.endsWith('/me/bootstrap')
          ? _problem401('auth.session_revoked')
          : null;

      await harness.controller.reloadPermissions();
      await _settle();

      expect(harness.state.phase, ConnectionPhase.authRequired);
      expect(harness.state.errorMessage, AppStrings.loginSessionEnded);
    },
  );

  test(
    'session.revoked de la propia sesión lleva al login con su motivo',
    () async {
      await signIn();
      harness.onRequest = (RequestOptions options) =>
          options.uri.path.endsWith('/me/bootstrap')
          ? _problem401('auth.session_revoked')
          : null;

      _PumpChannel.pump.add(
        _frame('session.revoked', <String, Object?>{
          'session_id': harness.state.tokens!.sessionId,
          'reason_code': 'password_changed',
        }),
      );
      await _settle();

      expect(harness.state.phase, ConnectionPhase.authRequired);
      expect(harness.state.errorMessage, AppStrings.loginPasswordChanged);
    },
  );

  test(
    'F3: un status_changed falso con bootstrap 200 no cierra la sesión',
    () async {
      await signIn();
      final int before = harness.requestsTo('/me/bootstrap').length;

      _PumpChannel.pump.add(
        _frame('account.status_changed', <String, Object?>{
          'status': 'disabled',
        }),
      );
      await _settle();

      expect(harness.requestsTo('/me/bootstrap').length, before + 1);
      expect(harness.state.phase, ConnectionPhase.authenticated);
      expect(harness.state.tokens, isNotNull);
      expect(harness.state.user, isNotNull);
    },
  );

  test(
    'F3: un session.revoked propio falso con bootstrap 200 no cierra',
    () async {
      await signIn();

      _PumpChannel.pump.add(
        _frame('session.revoked', <String, Object?>{
          'session_id': harness.state.tokens!.sessionId,
          'reason_code': 'user_revoked_all',
        }),
      );
      await _settle();

      expect(harness.state.phase, ConnectionPhase.authenticated);
      expect(harness.state.tokens, isNotNull);
    },
  );

  test('session.revoked de otra sesión relee la lista y no cierra', () async {
    await signIn();
    final int before = harness.requestsTo('/me/sessions').length;

    _PumpChannel.pump.add(
      _frame('session.revoked', <String, Object?>{
        'session_id': 'another-session',
        'reason_code': 'user_revoked',
      }),
    );
    await _settle();

    expect(harness.requestsTo('/me/sessions').length, before + 1);
    expect(harness.state.phase, ConnectionPhase.authenticated);
  });

  test(
    'canal real: cierre sin evento y refresh rechazado acaba en login, sin bucle',
    () async {
      await signIn();
      final ManualRealtimeScheduler scheduler = ManualRealtimeScheduler();
      harness.onRequest = (RequestOptions options) {
        final String path = options.uri.path;
        if (path.endsWith('/events')) {
          final String frames =
              sseFrame('hello', <String, Object?>{
                'session_id': 's1',
                'heartbeat_s': 15,
                'stream_ttl_s': 840,
              }) +
              sseFrame('reauthorize_required', <String, Object?>{
                'reason': 'session_invalid',
              });
          return ResponseBody(
            Stream<Uint8List>.value(Uint8List.fromList(utf8.encode(frames))),
            200,
            headers: <String, List<String>>{
              Headers.contentTypeHeader: <String>['text/event-stream'],
            },
          );
        }
        if (path.endsWith('/auth/refresh')) {
          return _problem401('auth.session_revoked');
        }
        return null;
      };
      final RealtimeChannel channel = RealtimeChannel(
        dio: harness.container.read(sessionDioProvider),
        baseUrl: () => harness.state.server?.url,
        refreshTokens: harness.controller.refreshAccessToken,
        scheduler: scheduler.call,
      );

      channel.start();
      await _settle();

      expect(harness.state.phase, ConnectionPhase.authRequired);
      expect(harness.state.errorMessage, AppStrings.loginSessionEnded);
      expect(harness.requestsTo('/auth/refresh').length, 1);
      expect(harness.requestsTo('/events').length, 1);
      channel.close();
    },
  );
}

String sseFrame(String name, Map<String, Object?> data) {
  final String envelope = jsonEncode(<String, Object?>{
    'v': 1,
    'type': name,
    'ts': '2026-11-07T10:00:00Z',
    'data': data,
  });
  return 'event: $name\ndata: $envelope\n\n';
}
