// M24b C5: pantalla «Server settings» (06a-06d / D06) y cambio de retención
// (07a-07f / D07). Los cuerpos tienen la forma exacta que emite el servidor y
// pasan por el `fromJson` y el Dio reales; solo la red es un adaptador.

import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/app_colors.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/auth_repository.dart'
    show sessionDioProvider;
import 'package:melora_client/data/api/server_settings_repository.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/features/admin/admin_screen.dart';
import 'package:melora_client/features/profile/profile_screen.dart'
    show ProfileScreen, serverSettingsEntrySubtitle;
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

const String _retentionPath = '/api/v1/admin/settings/audit-retention';
const String _journalPath = '/api/v1/admin/status/security-journal';
const String _reauthPath = '/api/v1/auth/reauth';
final Color _highlightColor = AppColors.tint(AppColors.blueLight, 0.14);

Set<Permission> _permissions = <Permission>{};
String _serverName = 'music.melora.io';

class _Session extends SessionController {
  @override
  SessionState build() => SessionState(
    phase: ConnectionPhase.authenticated,
    server: ServerInfo(
      serverName: _serverName,
      url: 'http://192.168.1.20:8080',
      productId: 'melora',
      apiVersion: 'v1',
      minimumClientVersion: '1.0.0',
      authenticationRequired: true,
      serverVersion: '1.4.0',
      serverFeatures: const <String>[],
    ),
    user: User(
      id: 'u-joel',
      username: 'joel',
      displayName: 'Joel',
      email: 'joel@melora.test',
      role: Role.owner,
      permissions: _permissions,
      avatarArtworkId: null,
      memberSince: DateTime.utc(2026),
      trackCount: 0,
    ),
    permissions: _permissions,
    rememberDevice: false,
    activeSessions: const [],
  );

  @override
  Future<void> refreshActiveSessions() async {}
}

class _Call {
  _Call(this.method, this.path, this.data);
  final String method;
  final String path;
  final Object? data;
}

class _Adapter implements HttpClientAdapter {
  _Adapter(this.handler);
  final FutureOr<ResponseBody> Function(RequestOptions options) handler;
  final List<_Call> calls = <_Call>[];

  int count(String method, String path) =>
      calls.where((_Call c) => c.method == method && c.path == path).length;

  @override
  void close({bool force = false}) {}

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    calls.add(_Call(options.method, options.uri.path, options.data));
    return handler(options);
  }
}

ResponseBody _json(Object body, [int status = 200]) => ResponseBody.fromString(
  jsonEncode(body),
  status,
  headers: <String, List<String>>{
    Headers.contentTypeHeader: <String>[
      status >= 400 ? 'application/problem+json' : 'application/json',
    ],
  },
);

/// 200 con content-type JSON y un cuerpo que no es JSON.
ResponseBody _undecodableOk() => ResponseBody.fromString(
  'esto no es json',
  200,
  headers: <String, List<String>>{
    Headers.contentTypeHeader: <String>['application/json'],
  },
);

/// La forma de `problem_json.problem_response` (ADR-0011 §2): `code` y los
/// campos extra, como `errors`, en el nivel superior.
ResponseBody _problem(
  int status,
  String code, {
  List<Map<String, Object?>>? errors,
}) => _json(<String, Object?>{
  'type': 'about:blank',
  'title': code,
  'status': status,
  'detail': 'detalle',
  'code': code,
  'request_id': 'req-1',
  'retry_after_s': null,
  'errors': ?errors,
}, status);

Map<String, Object?> _journal({
  bool alarm = false,
  int pending = 0,
  int? age,
  bool writable = true,
}) => <String, Object?>{
  'alarm': alarm,
  'pending_lines': pending,
  'oldest_pending_age_seconds': age,
  'is_writable': writable,
};

ResponseBody _saved(int days, int previous) => _json(<String, Object?>{
  'retention_days': days,
  'previous_retention_days': previous,
});

ResponseBody _fieldRejected(String code, [String field = 'retention_days']) =>
    _problem(
      422,
      'validation_error',
      errors: <Map<String, Object?>>[
        <String, Object?>{'field': field, 'code': code},
      ],
    );

ResponseBody _belowMinimum() => _fieldRejected('below_minimum');

/// El servidor tal como está al empezar: 365 días y diario sano.
class _Server {
  int retentionStatus = 200;

  /// Lo que devuelve el `GET`; un `PUT` aceptado lo cambia, como el real.
  int servedDays = 365;

  /// El `PUT` no llega: no hay respuesta HTTP.
  bool putConnectionError = false;
  Object journal = _journal();

  /// Respuestas del `PUT`, en orden; la última se repite.
  List<ResponseBody Function()> puts = <ResponseBody Function()>[];
  int putIndex = 0;

  /// Si se da, el `PUT` espera a que se complete.
  Completer<void>? putGate;

  Future<ResponseBody> handle(RequestOptions o) async {
    if (o.uri.path == _retentionPath && o.method == 'GET') {
      return retentionStatus == 200
          ? _json(<String, Object?>{'retention_days': servedDays})
          : _problem(retentionStatus, 'unavailable');
    }
    if (o.uri.path == _retentionPath && o.method == 'PUT') {
      await putGate?.future;
      if (putConnectionError) {
        throw DioException.connectionError(
          requestOptions: o,
          reason: 'sin red',
        );
      }
      final int at = putIndex < puts.length ? putIndex : puts.length - 1;
      putIndex++;
      final ResponseBody response = puts[at]();
      if (response.statusCode == 200) {
        servedDays = (o.data as Map<String, dynamic>)['retention_days'] as int;
      }
      return response;
    }
    if (o.uri.path == _journalPath) {
      return _json(journal);
    }
    if (o.uri.path == _reauthPath) {
      return _json(<String, Object?>{
        'reauthenticated_at': '2026-11-12T10:00:00Z',
        'fresh_for_seconds': 300,
      });
    }
    return _problem(404, 'not_found');
  }
}

late _Server _server;
late _Adapter _adapter;

Future<void> _pump(
  WidgetTester tester,
  MeloraShell shell, {
  Widget home = const AdminScreen(section: 'settings'),
}) async {
  tester.view.physicalSize = shell == MeloraShell.mobile
      ? const Size(412, 900)
      : const Size(1400, 900);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  _adapter = _Adapter(_server.handle);
  final ProviderContainer container = ProviderContainer(
    overrides: [
      platformOverrideProvider.overrideWithValue(shell),
      sessionControllerProvider.overrideWith(_Session.new),
      sessionDioProvider.overrideWithValue(Dio()..httpClientAdapter = _adapter),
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
        home: home,
      ),
    ),
  );
  await tester.pumpAndSettle();
}

Future<void> _openEditor(WidgetTester tester) async {
  await tester.tap(find.text(AppStrings.settingsChange));
  await tester.pumpAndSettle();
}

Future<void> _tapSave(WidgetTester tester) async {
  await tester.tap(find.text(AppStrings.retentionSave));
  await tester.pump();
}

int _highlightedRows(WidgetTester tester) => tester
    .widgetList<AnimatedContainer>(find.byType(AnimatedContainer))
    .where(
      (AnimatedContainer c) =>
          (c.decoration as BoxDecoration?)?.color == _highlightColor,
    )
    .length;

void main() {
  setUp(() {
    _server = _Server();
    _serverName = 'music.melora.io';
    _permissions = <Permission>{
      Permission.serverSettingsRead,
      Permission.serverSettingsManage,
      Permission.serverStatusRead,
    };
  });

  group('contratos', () {
    test('SecurityJournalStatus.fromJson sobre la forma real', () {
      final SecurityJournalStatus? status = SecurityJournalStatus.fromJson(
        _journal(alarm: true, pending: 37, age: 7200),
      );
      expect(status!.pendingLines, 37);
      expect(status.oldestPendingAgeSeconds, 7200);
      expect(status.needsAttention, isTrue);
      expect(SecurityJournalStatus.fromJson(_journal())!.needsAttention, false);
      expect(
        SecurityJournalStatus.fromJson(
          _journal(writable: false),
        )!.needsAttention,
        isTrue,
      );
      expect(SecurityJournalStatus.fromJson('basura'), isNull);
      expect(
        SecurityJournalStatus.fromJson(<String, Object?>{'alarm': true}),
        isNull,
      );
    });

    test('el PUT distingue reauth, below_minimum y fallo', () async {
      Future<RetentionChangeResult> put(ResponseBody Function() body) {
        final ServerSettingsRepository repository = ServerSettingsRepository(
          Dio()..httpClientAdapter = _Adapter((_) => body()),
        );
        return repository.changeAuditRetention(
          baseUrl: 'http://melora.test/',
          days: 200,
        );
      }

      expect(
        await put(() => _saved(200, 365)),
        isA<RetentionChanged>().having(
          (RetentionChanged r) => r.days,
          'days',
          200,
        ),
      );
      expect(
        await put(() => _problem(403, 'auth.reauth_required')),
        isA<RetentionReauthRequired>(),
      );
      expect(await put(_belowMinimum), isA<RetentionBelowMinimum>());
      expect(
        await put(() => _problem(503, 'unavailable')),
        isA<RetentionChangeFailure>().having(
          (RetentionChangeFailure r) => r.reachedServer,
          'reachedServer',
          true,
        ),
      );
      expect(
        await put(() => _problem(403, 'auth.permission_denied')),
        isA<RetentionPermissionDenied>(),
      );
      expect(
        await put(() => _fieldRejected('less_than_equal')),
        isA<RetentionAboveMaximum>(),
      );
      expect(
        await put(() => _fieldRejected('int_type')),
        isA<RetentionInvalidDays>(),
      );
      // Un 422 de otro campo no es un error de `retention_days`.
      expect(
        await put(() => _fieldRejected('missing', 'otro')),
        isA<RetentionChangeFailure>(),
      );
      // 200 con cuerpo que no es el contrato: probablemente guardó.
      expect(
        await put(() => _json(<String, Object?>{'x': 1})),
        isA<RetentionChangeUnconfirmed>(),
      );
      expect(
        await put(_undecodableOk),
        isA<RetentionChangeUnconfirmed>(),
      );
    });
  });

  for (final MeloraShell shell in MeloraShell.values) {
    group('Server settings (${shell.name})', () {
      testWidgets('06a: normal, nombre de solo lectura', (tester) async {
        await _pump(tester, shell);

        expect(find.text(AppStrings.settingsServerNameHelp), findsOne);
        expect(find.text('music.melora.io'), findsOne);
        expect(find.text('365 days'), findsOne);
        expect(find.text(AppStrings.settingsChange), findsOne);
        expect(find.text(AppStrings.settingsJournalHealthy), findsOne);
      });

      if (shell == MeloraShell.mobile) {
        testWidgets('06a móvil: el valor es subtítulo y «Change» es una píldora '
            'de al menos 48 px', (tester) async {
          await _pump(tester, shell);

          // El valor vive en la columna de la etiqueta, no a la derecha.
          final double valueLeft = tester.getTopLeft(find.text('365 days')).dx;
          final double labelLeft = tester
              .getTopLeft(find.text(AppStrings.settingsRetention))
              .dx;
          expect(valueLeft, labelLeft);

          final Finder pill = find.byKey(
            const ValueKey<String>('settings-pill-Change'),
          );
          final Size size = tester.getSize(pill);
          expect(size.width, greaterThanOrEqualTo(48));
          expect(size.height, greaterThanOrEqualTo(48));
          expect(
            tester.getCenter(pill).dx,
            greaterThan(tester.getCenter(find.text('365 days')).dx),
          );
        });
      }

      testWidgets('07c: mientras guarda el campo no se puede editar', (
        tester,
      ) async {
        _server.putGate = Completer<void>();
        _server.puts = <ResponseBody Function()>[() => _saved(200, 365)];
        await _pump(tester, shell);
        await _openEditor(tester);
        expect(tester.widget<TextField>(find.byType(TextField)).enabled, true);

        await tester.enterText(find.byType(TextField), '200');
        await _tapSave(tester);
        await tester.pump();

        expect(tester.widget<TextField>(find.byType(TextField)).enabled, false);

        _server.putGate!.complete();
        await tester.pumpAndSettle(const Duration(milliseconds: 100));
        await tester.pump(const Duration(seconds: 3));
      });

      if (shell == MeloraShell.mobile) {
        testWidgets('07a móvil: «days» va dentro del campo, sin etiqueta', (
          tester,
        ) async {
          await _pump(tester, shell);
          await _openEditor(tester);
          expect(
            find.descendant(
              of: find.byType(TextField),
              matching: find.text(AppStrings.retentionDaysSuffix),
            ),
            findsOne,
          );
          expect(find.text(AppStrings.retentionField), findsNothing);
        });

        testWidgets('07a móvil: sin etiqueta visible, el lector dice «Days»', (
          tester,
        ) async {
          await _pump(tester, shell);
          await _openEditor(tester);

          expect(
            tester.getSemantics(find.byType(TextField)).label,
            contains(AppStrings.retentionField),
          );
        });
      }

      testWidgets('06b: el diario pide atención', (tester) async {
        _server.journal = _journal(alarm: true, pending: 37, age: 7200);
        await _pump(tester, shell);

        expect(
          find.text('Needs attention: 37 lines pending, oldest 2 h'),
          findsOne,
        );
        expect(find.text(AppStrings.settingsJournalHealthy), findsNothing);
      });

      testWidgets(
        '06c: retención sin cargar, diario no escribible, sin nombre',
        (tester) async {
          _serverName = '';
          _server.retentionStatus = 503;
          _server.journal = _journal(writable: false);
          await _pump(tester, shell);

          expect(find.text('192.168.1.20'), findsOne);
          expect(find.text(AppStrings.settingsRetentionFailed), findsOne);
          expect(find.text(AppStrings.settingsJournalNotWritable), findsOne);
          expect(find.text(AppStrings.settingsChange), findsNothing);

          // «Try again» relee solo la retención.
          _server.retentionStatus = 200;
          final int journalCalls = _adapter.count('GET', _journalPath);
          await tester.tap(find.text(AppStrings.settingsTryAgain).first);
          await tester.pumpAndSettle();
          expect(find.text('365 days'), findsOne);
          expect(_adapter.count('GET', _journalPath), journalCalls);
        },
      );

      testWidgets('06d: sin manage la retención es de solo lectura', (
        tester,
      ) async {
        _permissions = <Permission>{
          Permission.serverSettingsRead,
          Permission.serverStatusRead,
        };
        await _pump(tester, shell);

        expect(find.text('365 days'), findsOne);
        expect(find.text(AppStrings.settingsChange), findsNothing);
      });

      testWidgets('sin server.status.read la fila del diario se oculta', (
        tester,
      ) async {
        _permissions = <Permission>{
          Permission.serverSettingsRead,
          Permission.serverSettingsManage,
        };
        await _pump(tester, shell);

        expect(find.text(AppStrings.settingsJournal), findsNothing);
        expect(_adapter.count('GET', _journalPath), 0);
        expect(find.text('365 days'), findsOne);
      });

      testWidgets('07: 403 reauth, hoja, reintento y éxito con resaltado', (
        tester,
      ) async {
        _server.puts = <ResponseBody Function()>[
          () => _problem(403, 'auth.reauth_required'),
          () => _saved(200, 365),
        ];
        await _pump(tester, shell);
        await _openEditor(tester);

        await tester.enterText(find.byType(TextField), '200');
        await _tapSave(tester);
        await tester.pump(const Duration(seconds: 1));

        // La hoja de contraseña está encima del editor.
        expect(find.text(AppStrings.reauthContinue), findsOne);
        expect(_adapter.count('PUT', _retentionPath), 1);
        // La hoja acaba de montarse: se deja terminar su deslizamiento.
        await tester.pump(const Duration(seconds: 1));

        await tester.enterText(
          find.widgetWithText(TextField, AppStrings.reauthPassword),
          'hunter2-correct',
        );
        await tester.tap(find.text(AppStrings.reauthContinue));
        await tester.pumpAndSettle(const Duration(milliseconds: 100));

        expect(_adapter.count('PUT', _retentionPath), 2);
        expect(
          _adapter.calls.where((_Call c) => c.method == 'PUT').last.data,
          <String, int>{'retention_days': 200},
        );
        expect(find.text('200 days'), findsOne);
        expect(find.text('365 days'), findsNothing);
        expect(_highlightedRows(tester), 1);

        // El resaltado se apaga solo.
        await tester.pump(const Duration(seconds: 3));
        await tester.pumpAndSettle();
        expect(_highlightedRows(tester), 0);
      });

      testWidgets(
        '07d: 422 below_minimum queda en el campo y conserva el valor',
        (tester) async {
          _server.puts = <ResponseBody Function()>[_belowMinimum];
          await _pump(tester, shell);
          await _openEditor(tester);

          await tester.enterText(find.byType(TextField), '30');
          await _tapSave(tester);
          await tester.pumpAndSettle();

          expect(find.text('✕ ${AppStrings.retentionBelowMinimum}'), findsOne);
          expect(find.text('30'), findsOne);
          expect(find.text('365 days'), findsOne);
        },
      );

      testWidgets('07e: error de red conserva el valor tecleado', (
        tester,
      ) async {
        _server.puts = <ResponseBody Function()>[
          () => _problem(503, 'unavailable'),
        ];
        await _pump(tester, shell);
        await _openEditor(tester);

        await tester.enterText(find.byType(TextField), '200');
        await _tapSave(tester);
        await tester.pumpAndSettle();

        // Un 503 llegó al servidor: no se habla de red.
        expect(find.text(AppStrings.retentionServerError), findsOne);
        expect(find.text(AppStrings.retentionNetworkError), findsNothing);
        expect(find.text('200'), findsOne);
        expect(find.text(AppStrings.retentionRetry), findsOne);
        expect(find.text('365 days'), findsOne);
      });

      testWidgets('M1: sin respuesta sí habla de red', (tester) async {
        _server.putConnectionError = true;
        await _pump(tester, shell);
        await _openEditor(tester);
        await tester.enterText(find.byType(TextField), '200');
        await _tapSave(tester);
        await tester.pumpAndSettle();

        expect(find.text(AppStrings.retentionNetworkError), findsOne);
        expect(find.text(AppStrings.retentionServerError), findsNothing);
      });

      Future<void> saveAndExpect(
        WidgetTester tester,
        ResponseBody Function() response,
        String days,
        String message, {
        bool isField = false,
      }) async {
        _server.puts = <ResponseBody Function()>[response];
        await _pump(tester, shell);
        await _openEditor(tester);
        await tester.enterText(find.byType(TextField), days);
        await _tapSave(tester);
        await tester.pumpAndSettle();
        expect(
          find.text(isField ? '✕ $message' : message),
          findsOne,
          reason: message,
        );
        expect(find.text(AppStrings.retentionNetworkError), findsNothing);
        expect(find.text('365 days'), findsOne);
      }

      testWidgets('M1: 422 sobre el máximo es error del campo', (tester) async {
        await saveAndExpect(
          tester,
          () => _fieldRejected('less_than_equal'),
          '36500',
          AppStrings.retentionAboveMaximum,
          isField: true,
        );
      });

      testWidgets('M1: otro 422 de retention_days es error del campo', (
        tester,
      ) async {
        await saveAndExpect(
          tester,
          () => _fieldRejected('int_type'),
          '200',
          AppStrings.retentionInvalid,
          isField: true,
        );
      });

      testWidgets('M1: 403 de permiso no habla de red', (tester) async {
        await saveAndExpect(
          tester,
          () => _problem(403, 'auth.permission_denied'),
          '200',
          AppStrings.retentionPermissionDenied,
        );
      });

      for (final (String name, ResponseBody Function() body) in [
        ('otra forma', () => _json(<String, Object?>{'x': 1})),
        ('no decodificable', _undecodableOk),
      ]) {
        testWidgets('O1: 2xx $name no afirma que no cambió y relee', (
          tester,
        ) async {
          _server.puts = <ResponseBody Function()>[body];
          await _pump(tester, shell);
          final int readsBefore = _adapter.count('GET', _retentionPath);
          await _openEditor(tester);
          await tester.enterText(find.byType(TextField), '200');
          await _tapSave(tester);
          await tester.pumpAndSettle();

          expect(find.text(AppStrings.retentionUnconfirmed), findsOne);
          expect(find.text(AppStrings.retentionServerError), findsNothing);
          expect(find.text(AppStrings.retentionNetworkError), findsNothing);
          expect(_adapter.count('GET', _retentionPath), readsBefore + 1);
        });
      }

      testWidgets('M1: el máximo se valida en el cliente sin enviar', (
        tester,
      ) async {
        await _pump(tester, shell);
        await _openEditor(tester);
        await tester.enterText(find.byType(TextField), '36501');
        await _tapSave(tester);
        await tester.pumpAndSettle();

        expect(find.text('✕ ${AppStrings.retentionAboveMaximum}'), findsOne);
        expect(_adapter.count('PUT', _retentionPath), 0);
      });

      testWidgets('07c: mientras guarda dice «Saving…» y no se repite', (
        tester,
      ) async {
        _server.putGate = Completer<void>();
        _server.puts = <ResponseBody Function()>[() => _saved(200, 365)];
        await _pump(tester, shell);
        await _openEditor(tester);

        await tester.enterText(find.byType(TextField), '200');
        await _tapSave(tester);
        await tester.pump();

        expect(find.text(AppStrings.retentionSaving), findsOne);
        await tester.tap(find.text(AppStrings.retentionSaving));
        await tester.pump(const Duration(milliseconds: 100));
        expect(_adapter.count('PUT', _retentionPath), 1);

        _server.putGate!.complete();
        await tester.pumpAndSettle(const Duration(milliseconds: 100));
        await tester.pump(const Duration(seconds: 3));
        expect(find.text('200 days'), findsOne);
      });
    });
  }

  testWidgets(
    'H1: tras guardar, el perfil y la pantalla reabierta ven el nuevo',
    (tester) async {
      _server.puts = <ResponseBody Function()>[() => _saved(200, 365)];
      await _pump(
        tester,
        MeloraShell.mobile,
        home: Builder(
          builder: (BuildContext context) => Scaffold(
            body: Column(
              children: <Widget>[
                Consumer(
                  builder: (_, WidgetRef ref, _) =>
                      Text(serverSettingsEntrySubtitle(ref)),
                ),
                TextButton(
                  onPressed: () => Navigator.of(context).push(
                    MaterialPageRoute<void>(
                      builder: (_) => const AdminScreen(section: 'settings'),
                    ),
                  ),
                  child: const Text('abrir'),
                ),
              ],
            ),
          ),
        ),
      );
      expect(find.text('Audit log kept 365 days'), findsOne);

      await tester.tap(find.text('abrir'));
      await tester.pumpAndSettle();
      await _openEditor(tester);
      await tester.enterText(find.byType(TextField), '200');
      await _tapSave(tester);
      await tester.pumpAndSettle(const Duration(milliseconds: 100));
      await tester.pump(const Duration(seconds: 3));
      expect(find.text('200 days'), findsOne);

      tester.state<NavigatorState>(find.byType(Navigator)).pop();
      await tester.pumpAndSettle();
      expect(find.text('Audit log kept 200 days'), findsOne);
      expect(find.text('Audit log kept 365 days'), findsNothing);

      await tester.tap(find.text('abrir'));
      await tester.pumpAndSettle();
      expect(find.text('200 days'), findsOne);
      expect(find.text('365 days'), findsNothing);
    },
  );

  group('subtítulo de la fila en los hubs', () {
    Future<void> pumpRow(WidgetTester tester) => _pump(
      tester,
      MeloraShell.mobile,
      home: Scaffold(
        body: Consumer(
          builder: (_, WidgetRef ref, _) =>
              Text(serverSettingsEntrySubtitle(ref)),
        ),
      ),
    );

    testWidgets('«Audit log kept {n} days»', (tester) async {
      await pumpRow(tester);
      expect(find.text('Audit log kept 365 days'), findsOne);
    });

    testWidgets('con la alarma el subtítulo sigue siendo la retención', (
      tester,
    ) async {
      _server.journal = _journal(alarm: true, pending: 3, age: 60);
      await pumpRow(tester);
      expect(find.text('Audit log kept 365 days'), findsOne);
      expect(find.text(AppStrings.settingsEntryAttention), findsNothing);
    });

    testWidgets('con la alarma, la fila del perfil muestra la retención y '
        'el aviso con icono', (tester) async {
      _server.journal = _journal(alarm: true, pending: 3, age: 60);
      await _pump(
        tester,
        MeloraShell.mobile,
        home: const Scaffold(body: ProfileScreen()),
      );
      expect(find.text('Audit log kept 365 days'), findsOne);
      expect(find.text(AppStrings.settingsEntryAttention), findsOne);
      expect(
        find.descendant(
          of: find.ancestor(
            of: find.text(AppStrings.settingsEntryAttention),
            matching: find.byType(Row),
          ).first,
          matching: find.byIcon(Icons.warning_amber_rounded),
        ),
        findsOne,
      );
    });

    testWidgets('«—» si no se pudo leer', (tester) async {
      _server.retentionStatus = 503;
      await pumpRow(tester);
      expect(find.text('—'), findsOne);
    });
  });
}
