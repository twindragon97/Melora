// M24a-2 C4: registro de auditoría (frames 11 / D11). El JSON de aquí tiene la
// forma que emite `GET /api/v1/admin/audit`, con `fromJson` real: una persona
// seudonimizada llega SIN `user_id` ni `display_name`, y un evento sin persona
// destino trae `target_user: null` y un `resource`.
library;

import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/admin_audit_repository.dart';
import 'package:melora_client/data/api/auth_repository.dart'
    show sessionDioProvider;
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/features/admin/admin_audit_view.dart';
import 'package:melora_client/features/admin/admin_screen.dart';
import 'package:melora_client/features/profile/profile_screen.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/restricted_state.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

Map<String, Object?> _person(String name, String role) => <String, Object?>{
  'user_id': 'id-$name',
  'display_name': name,
  'role_at_time': role,
};

Map<String, Object?> _event(
  String id,
  String action, {
  Map<String, Object?>? actor,
  Map<String, Object?>? target,
  Map<String, Object?>? resource,
  Map<String, Object?> summary = const <String, Object?>{},
}) => <String, Object?>{
  'id': id,
  'occurred_at': DateTime.now().toUtc().toIso8601String(),
  'action': action,
  'outcome': 'success',
  'resource': resource,
  'actor': <String, Object?>{
    'kind': 'user',
    ...(actor ?? _person('joel', 'owner')),
  },
  'target_user': target,
  'change_summary': summary,
  'reason': null,
  'reason_redacted': false,
};

Map<String, Object?> _page1() => <String, Object?>{
  'items': <Object?>[
    _event('e1', 'users.disable', target: _person('luis', 'listener')),
    _event(
      'e2',
      'users.role.change',
      target: _person('marta', 'admin'),
      summary: <String, Object?>{
        'role_before': 'listener',
        'role_after': 'admin',
      },
    ),
    _event(
      'e3',
      'users.delete',
      // Seudonimizado: sin user_id ni display_name.
      actor: <String, Object?>{
        'pseudonym': 'user-7f3a',
        'role_at_time': 'listener',
      },
      target: <String, Object?>{'pseudonym': 'user-7f3a'},
    ),
    _event(
      'e4',
      'invite.create',
      resource: <String, Object?>{'type': 'invite', 'id': 'inv-1'},
    ),
  ],
  'next_cursor': 'cursor-2',
};

Map<String, Object?> _page2() => <String, Object?>{
  'items': <Object?>[
    _event(
      'e5',
      'auth.session.revoked',
      summary: <String, Object?>{'scope': 'others', 'revoked_count': 2},
    ),
  ],
  'next_cursor': null,
};

typedef _Handler = FutureOr<ResponseBody> Function(RequestOptions options);

class _Adapter implements HttpClientAdapter {
  _Adapter(this.handler);

  final _Handler handler;
  final List<Map<String, String>> queries = <Map<String, String>>[];

  @override
  void close({bool force = false}) {}

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    if (options.uri.path == '/api/v1/admin/audit') {
      queries.add(options.uri.queryParameters);
    }
    return handler(options);
  }
}

ResponseBody _json(Object body, [int status = 200]) => ResponseBody.fromString(
  jsonEncode(body),
  status,
  headers: <String, List<String>>{
    Headers.contentTypeHeader: <String>['application/json'],
  },
);

/// Primera página sin cursor; la segunda con `cursor=cursor-2`.
_Handler _okServer() => (RequestOptions options) {
  if (options.uri.path != '/api/v1/admin/audit') {
    return ResponseBody.fromString('', 404);
  }
  return _json(
    options.uri.queryParameters['cursor'] == 'cursor-2' ? _page2() : _page1(),
  );
};

class _Session extends SessionController {
  _Session(this.permissions);

  final Set<Permission> permissions;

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
      id: 'u-joel',
      username: 'joel',
      displayName: 'Joel',
      email: 'joel@melora.test',
      role: Role.owner,
      permissions: permissions,
      avatarArtworkId: null,
      memberSince: DateTime.utc(2026),
      trackCount: 0,
    ),
    permissions: permissions,
    rememberDevice: false,
    activeSessions: const [],
  );

  @override
  Future<void> refreshActiveSessions() async {}
}

const Set<Permission> _withAudit = <Permission>{
  Permission.usersRead,
  Permission.auditRead,
};

Future<_Adapter> _pump(
  WidgetTester tester,
  MeloraShell shell,
  _Handler handler, {
  Set<Permission> permissions = _withAudit,
  Widget home = const AdminScreen(section: 'audit'),
  bool settle = true,
}) async {
  tester.view.physicalSize = shell == MeloraShell.mobile
      ? const Size(412, 2400)
      : const Size(1400, 2400);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final _Adapter adapter = _Adapter(handler);
  final ProviderContainer container = ProviderContainer(
    overrides: [
      platformOverrideProvider.overrideWithValue(shell),
      playbackSchedulerProvider.overrideWithValue((_, _) {}),
      toastSchedulerProvider.overrideWithValue((_, _) {}),
      sessionControllerProvider.overrideWith(() => _Session(permissions)),
      sessionDioProvider.overrideWithValue(Dio()..httpClientAdapter = adapter),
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
  if (settle) {
    await tester.pumpAndSettle();
  } else {
    await tester.pump();
  }
  return adapter;
}

void main() {
  group('AdminAuditRepository', () {
    late _Adapter adapter;

    Future<AuditPageResult> fetch(
      _Handler handler, {
      String? actionFamily,
      DateTime? occurredFrom,
      String? cursor,
    }) {
      adapter = _Adapter(handler);
      return AdminAuditRepository(Dio()..httpClientAdapter = adapter).fetch(
        baseUrl: 'http://melora.test/',
        actionFamily: actionFamily,
        occurredFrom: occurredFrom,
        cursor: cursor,
      );
    }

    test('lee la forma del servidor: seudónimo, recurso y cursor', () async {
      final AuditPageResult result = await fetch((_) => _json(_page1()));
      final AuditPageLoaded page = result as AuditPageLoaded;
      expect(page.events.map((AuditEvent e) => e.id), <String>[
        'e1',
        'e2',
        'e3',
        'e4',
      ]);
      expect(page.nextCursor, 'cursor-2');
      expect(page.events[0].actor.displayName, 'joel');
      expect(page.events[0].actor.roleAtTime, 'owner');
      expect(page.events[0].targetUser?.displayName, 'luis');
      expect(page.events[1].changeSummary['role_after'], 'admin');
      // Seudonimizada: solo seudónimo, sin nombre.
      expect(page.events[2].actor.isPseudonymized, isTrue);
      expect(page.events[2].actor.pseudonym, 'user-7f3a');
      expect(page.events[2].actor.displayName, isNull);
      // Recurso en vez de persona destino.
      expect(page.events[3].targetUser, isNull);
      expect(page.events[3].resource?.type, 'invite');
      expect(page.events[3].resource?.id, 'inv-1');
    });

    test('última página y lista vacía: sin cursor', () async {
      final AuditPageLoaded last =
          await fetch((_) => _json(_page2())) as AuditPageLoaded;
      expect(last.nextCursor, isNull);
      final AuditPageLoaded empty =
          await fetch(
                (_) => _json(<String, Object?>{
                  'items': <Object?>[],
                  'next_cursor': null,
                }),
              )
              as AuditPageLoaded;
      expect(empty.events, isEmpty);
      expect(empty.nextCursor, isNull);
    });

    test(
      'envía solo los parámetros que se piden, con zona en la fecha',
      () async {
        await fetch((_) => _json(_page2()));
        expect(adapter.queries.single, isEmpty);

        await fetch(
          (_) => _json(_page2()),
          actionFamily: 'users',
          occurredFrom: DateTime.utc(2026, 11, 1, 10),
          cursor: 'abc',
        );
        expect(adapter.queries.single, <String, String>{
          'action_family': 'users',
          'occurred_from': '2026-11-01T10:00:00.000Z',
          'cursor': 'abc',
        });
      },
    );

    test('403, 503 y cuerpo ilegible son resultados distintos', () async {
      expect(
        await fetch((_) => _json(<String, Object>{'code': 'x'}, 403)),
        isA<AuditPageForbidden>(),
      );
      expect(
        await fetch((_) => _json(<String, Object>{'code': 'unavailable'}, 503)),
        isA<AuditPageUnavailable>(),
      );
      expect(
        await fetch((_) => _json(<String, Object>{'nope': 1})),
        isA<AuditPageFailure>(),
      );
    });
  });

  test('auditWhen: hoy, ayer, mismo año y otro año', () {
    final DateTime now = DateTime(2026, 11, 7, 12);
    expect(auditWhen(DateTime(2026, 11, 7, 10, 42), now), 'Today, 10:42');
    expect(auditWhen(DateTime(2026, 11, 6, 21, 3), now), 'Yesterday, 21:03');
    expect(auditWhen(DateTime(2026, 11, 4, 18, 30), now), 'Nov 4, 18:30');
    expect(auditWhen(DateTime(2025, 11, 4, 8, 5), now), 'Nov 4, 2025, 08:05');
  });

  test('auditSentence: cada acción de M24a y el respaldo genérico', () {
    AuditEvent event(
      String action, {
      Map<String, Object?> summary = const <String, Object?>{},
      Map<String, Object?>? target,
    }) => AuditEvent.fromJson(
      _event('x', action, summary: summary, target: target),
    );
    final Map<String, Object?> luis = _person('luis', 'listener');
    expect(
      auditSentence(event('users.enable', target: luis)),
      'joel enabled account luis',
    );
    expect(
      auditSentence(
        event(
          'users.permissions.change',
          target: luis,
          summary: <String, Object?>{
            'permissions_revoked_count': 2,
            'permissions_restored_count': 1,
          },
        ),
      ),
      'joel changed the permissions of luis (2 removed, 1 restored)',
    );
    expect(
      auditSentence(event('users.email.changed')),
      'joel changed their email',
    );
    expect(
      auditSentence(event('users.password.changed')),
      'joel changed their password',
    );
    expect(
      auditSentence(
        event(
          'users.profile.changed',
          summary: <String, Object?>{'field': 'display_name', 'changed': true},
        ),
      ),
      'joel changed their display name',
    );
    expect(
      auditSentence(event('users.create', target: luis)),
      'joel created account luis',
    );
    expect(auditSentence(event('someone.new')), 'joel · someone.new');
    // Sin los hechos, no se inventa nada.
    expect(
      auditSentence(event('users.role.change', target: luis)),
      'joel changed the role of luis',
    );
  });

  test('auditSentence: eventos de invitación con la forma del servidor', () {
    AuditEvent event(
      String action, {
      Map<String, Object?> summary = const <String, Object?>{},
      Map<String, Object?>? actor,
      Map<String, Object?>? target,
    }) => AuditEvent.fromJson(
      _event(
        'x',
        action,
        actor: actor,
        target: target,
        summary: summary,
        resource: <String, Object?>{'type': 'invite', 'id': 'inv-1'},
      ),
    );
    final Map<String, Object?> ana = _person('ana', 'listener');
    expect(
      auditSentence(
        event('invitations.create', summary: {'role': 'listener'}),
      ),
      'joel created a User invite',
    );
    expect(
      auditSentence(event('invitations.create', summary: {'role': 'admin'})),
      'joel created an Admin invite',
    );
    expect(
      auditSentence(
        event(
          'invitations.revoke',
          summary: {'role': 'listener', 'cause': 'manual'},
        ),
      ),
      'joel revoked a User invite',
    );
    expect(
      auditSentence(
        event(
          'invitations.revoke',
          summary: {'role': 'admin', 'cause': 'issuer_lost_authority'},
        ),
      ),
      'joel revoked an Admin invite when its creator lost access',
    );
    expect(
      auditSentence(
        AuditEvent.fromJson(<String, Object?>{
          ..._event(
            'x',
            'invitations.revoke',
            summary: {'role': 'listener', 'cause': 'failed_attempts'},
          ),
          'actor': <String, Object?>{'kind': 'system'},
        }),
      ),
      'A User invite was revoked after too many failed attempts',
    );
    // Causa desconocida o ausente: cae a la frase de «manual».
    expect(
      auditSentence(
        event(
          'invitations.revoke',
          summary: {'role': 'listener', 'cause': 'something_new'},
        ),
      ),
      'joel revoked a User invite',
    );
    expect(
      auditSentence(
        event('invitations.revoke', summary: {'role': 'listener'}),
      ),
      'joel revoked a User invite',
    );
    expect(
      auditSentence(
        event(
          'invitations.redeem',
          actor: ana,
          target: ana,
          summary: {'role': 'listener'},
        ),
      ),
      'ana accepted an invite',
    );
  });

  for (final (String name, MeloraShell shell) in <(String, MeloraShell)>[
    ('móvil', MeloraShell.mobile),
    ('escritorio', MeloraShell.desktop),
  ]) {
    group(name, () {
      testWidgets('enseña las frases en el orden del servidor', (tester) async {
        await _pump(tester, shell, _okServer());

        expect(find.text('joel disabled account luis'), findsOneWidget);
        expect(
          find.text('joel changed the role of marta from Listener to Admin'),
          findsOneWidget,
        );
        // Seudonimizado: «user-7f3a (pseudonymized)», nunca un nombre.
        expect(
          find.textContaining('user-7f3a (pseudonymized) deleted account'),
          findsOneWidget,
        );
        // Acción desconocida: respaldo genérico.
        expect(find.text('joel · invite.create'), findsOneWidget);

        final double first = tester
            .getTopLeft(find.text('joel disabled account luis'))
            .dy;
        final double second = tester
            .getTopLeft(
              find.text(
                'joel changed the role of marta from Listener to Admin',
              ),
            )
            .dy;
        final double fourth = tester
            .getTopLeft(find.text('joel · invite.create'))
            .dy;
        expect(first, lessThan(second));
        expect(second, lessThan(fourth));
      });

      testWidgets('chips: All, Invites, Accounts, Sign-ins y Last 7 days', (
        tester,
      ) async {
        final _Adapter adapter = await _pump(tester, shell, _okServer());
        expect(adapter.queries.last, isEmpty);

        expect(find.text('Invites'), findsOneWidget);
        expect(find.text(AppStrings.auditFilterAll), findsOneWidget);

        await tester.tap(find.text(AppStrings.auditFilterInvites));
        await tester.pumpAndSettle();
        expect(adapter.queries.last, <String, String>{
          'action_family': 'invitations',
        });

        await tester.ensureVisible(find.text(AppStrings.auditFilterAccounts));
        await tester.tap(find.text(AppStrings.auditFilterAccounts));
        await tester.pumpAndSettle();
        expect(adapter.queries.last, <String, String>{
          'action_family': 'users',
        });

        await tester.ensureVisible(find.text(AppStrings.auditFilterSignIns));
        await tester.tap(find.text(AppStrings.auditFilterSignIns));
        await tester.pumpAndSettle();
        expect(adapter.queries.last, <String, String>{'action_family': 'auth'});

        // La fila de chips se desplaza en horizontal en móvil.
        await tester.ensureVisible(
          find.text(AppStrings.auditFilterLastSevenDays),
        );
        await tester.tap(find.text(AppStrings.auditFilterLastSevenDays));
        await tester.pumpAndSettle();
        final Map<String, String> recent = adapter.queries.last;
        expect(recent.keys, <String>['occurred_from']);
        final DateTime from = DateTime.parse(recent['occurred_from']!);
        expect(from.isUtc, isTrue);
        final Duration age = DateTime.now().toUtc().difference(from);
        expect(age, greaterThan(const Duration(days: 6, hours: 23)));
        expect(age, lessThan(const Duration(days: 7, minutes: 5)));

        await tester.ensureVisible(find.text(AppStrings.auditFilterAll));
        await tester.tap(find.text(AppStrings.auditFilterAll));
        await tester.pumpAndSettle();
        expect(adapter.queries.last, isEmpty);
      });

      testWidgets('«Load more» añade la página siguiente con el cursor', (
        tester,
      ) async {
        final _Adapter adapter = await _pump(tester, shell, _okServer());
        expect(find.text('joel signed out 2 sessions'), findsNothing);

        await tester.ensureVisible(find.text(AppStrings.auditLoadMore));
        await tester.tap(find.text(AppStrings.auditLoadMore));
        await tester.pumpAndSettle();

        expect(adapter.queries.last, <String, String>{'cursor': 'cursor-2'});
        // Se añade; lo anterior sigue ahí.
        expect(find.text('joel signed out 2 sessions'), findsOneWidget);
        expect(find.text('joel disabled account luis'), findsOneWidget);
        // Sin más cursor, el botón desaparece.
        expect(find.text(AppStrings.auditLoadMore), findsNothing);
      });

      testWidgets('vacío no parece cargando ni fallo', (tester) async {
        await _pump(
          tester,
          shell,
          (_) => _json(<String, Object?>{
            'items': <Object?>[],
            'next_cursor': null,
          }),
        );
        expect(find.text(AppStrings.auditEmpty), findsOneWidget);
        expect(find.text(AppStrings.auditLoading), findsNothing);
        expect(find.text(AppStrings.auditLoadFailed), findsNothing);
        expect(find.text(AppStrings.auditRetry), findsNothing);
      });

      testWidgets('cargando no parece vacío ni fallo', (tester) async {
        final Completer<ResponseBody> pending = Completer<ResponseBody>();
        await _pump(tester, shell, (_) => pending.future, settle: false);
        await tester.pump();
        expect(find.text(AppStrings.auditLoading), findsOneWidget);
        expect(find.text(AppStrings.auditEmpty), findsNothing);
        expect(find.text(AppStrings.auditLoadFailed), findsNothing);
        pending.complete(_json(_page2()));
        await tester.pumpAndSettle();
        expect(find.text('joel signed out 2 sessions'), findsOneWidget);
      });

      testWidgets('un 503 deja error persistente y «Try again» recupera', (
        tester,
      ) async {
        bool failing = true;
        await _pump(
          tester,
          shell,
          (RequestOptions o) => failing
              ? _json(<String, Object>{'code': 'unavailable'}, 503)
              : _okServer()(o),
        );
        expect(find.text(AppStrings.auditUnavailable), findsOneWidget);
        expect(find.text(AppStrings.auditEmpty), findsNothing);

        failing = false;
        await tester.tap(find.text(AppStrings.auditRetry));
        await tester.pumpAndSettle();
        expect(find.text(AppStrings.auditUnavailable), findsNothing);
        expect(find.text('joel disabled account luis'), findsOneWidget);
      });

      testWidgets(
        'si «Load more» falla, la lista se conserva y el error queda',
        (tester) async {
          await _pump(
            tester,
            shell,
            (RequestOptions o) => o.uri.queryParameters['cursor'] == 'cursor-2'
                ? _json(<String, Object>{'code': 'unavailable'}, 503)
                : _okServer()(o),
          );
          await tester.ensureVisible(find.text(AppStrings.auditLoadMore));
          await tester.tap(find.text(AppStrings.auditLoadMore));
          await tester.pumpAndSettle();

          expect(find.text(AppStrings.auditLoadMoreFailed), findsOneWidget);
          expect(find.text('joel disabled account luis'), findsOneWidget);
          // Se puede volver a intentar con el mismo botón.
          expect(find.text(AppStrings.auditLoadMore), findsOneWidget);
        },
      );

      testWidgets('sin audit.read la pantalla es de acceso restringido', (
        tester,
      ) async {
        final _Adapter adapter = await _pump(
          tester,
          shell,
          _okServer(),
          permissions: const <Permission>{Permission.usersRead},
        );
        expect(find.byType(RestrictedState), findsOneWidget);
        expect(adapter.queries, isEmpty);
        expect(find.text('joel disabled account luis'), findsNothing);
      });
    });
  }

  group('entrada «Audit log» en el perfil', () {
    testWidgets('se ve con audit.read', (tester) async {
      await _pump(
        tester,
        MeloraShell.mobile,
        _okServer(),
        home: const ProfileScreen(),
      );
      await tester.scrollUntilVisible(
        find.text(AppStrings.auditTitle),
        200,
        scrollable: find.byType(Scrollable).first,
      );
      expect(find.text(AppStrings.auditTitle), findsOneWidget);
      expect(find.text(AppStrings.auditSub), findsOneWidget);
    });

    testWidgets('no se ve sin audit.read', (tester) async {
      await _pump(
        tester,
        MeloraShell.mobile,
        _okServer(),
        permissions: const <Permission>{Permission.usersRead},
        home: const ProfileScreen(),
      );
      await tester.scrollUntilVisible(
        find.text(AppStrings.adminUsersTitle),
        200,
        scrollable: find.byType(Scrollable).first,
      );
      expect(find.text(AppStrings.auditTitle), findsNothing);
    });
  });
}
