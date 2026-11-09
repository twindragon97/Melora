// M24a-2 C2: detalle de cuenta (05 / 05b / D05 / D05b). Los cuerpos tienen la
// forma que emite el servidor (`fromJson` real, problem+json con `code`).
library;

import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/routing/routes.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/admin_users_repository.dart';
import 'package:melora_client/data/api/auth_repository.dart'
    show sessionDioProvider;
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/features/admin/admin_screen.dart';
import 'package:melora_client/features/admin/admin_user_detail.dart';
import 'package:melora_client/state/admin_users.dart';
import 'package:melora_client/state/link_sharer.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/settings_group.dart' show AccountTile;
import 'package:melora_client/ui/strings/app_strings.dart';

Map<String, Object?> _allowed() => <String, Object?>{
  'allowed': true,
  'reason': null,
};

Map<String, Object?> _denied(String reason) => <String, Object?>{
  'allowed': false,
  'reason': reason,
};

/// Owner viendo a un oyente (05): todo lo que el servidor permite hoy.
Map<String, Object?> _listenerDetail({
  String status = 'active',
  List<String> revoked = const <String>[],
  List<String> revocable = const <String>['downloads.request'],
}) => <String, Object?>{
  'user_id': 'u-luis',
  'username': 'luis',
  'display_name': 'Luis',
  'role': 'listener',
  'status': status,
  'last_seen_at': null,
  'avatar_version': null,
  'is_self': false,
  'created_at': '2026-09-02T10:00:00Z',
  'email': 'luis@melora.test',
  'revoked_permissions': revoked,
  'revocable_permissions': revocable,
  'actions': <String, Object?>{
    'disable': status == 'active'
        ? _allowed()
        : _denied('users.target_disabled'),
    'enable': status == 'disabled'
        ? _allowed()
        : _denied('users.target_not_disabled'),
    'change_role': _allowed(),
    'edit_permissions': _allowed(),
    'reset_password': _denied('users.not_available_yet'),
    'delete': _denied('users.not_available_yet'),
    'make_owner': _denied('users.not_available_yet'),
  },
};

/// Admin viendo a otro admin (05b).
Map<String, Object?> _peerAdminDetail() {
  const String why = 'users.target_is_peer_admin';
  return <String, Object?>{
    ..._listenerDetail(),
    'user_id': 'u-luis',
    'role': 'admin',
    'actions': <String, Object?>{
      'disable': _denied(why),
      'enable': _denied('users.target_not_disabled'),
      'change_role': _denied(why),
      'edit_permissions': _denied(why),
      'reset_password': _denied(why),
      'delete': _denied(why),
      'make_owner': _denied(why),
    },
  };
}

Map<String, Object?> _selfDetail() => <String, Object?>{
  ..._listenerDetail(),
  'user_id': 'u-luis',
  'role': 'owner',
  'is_self': true,
  'actions': <String, Object?>{
    for (final String name in <String>[
      'disable',
      'enable',
      'change_role',
      'edit_permissions',
      'reset_password',
      'delete',
      'make_owner',
    ])
      name: _denied('users.target_is_self'),
  },
};

typedef _Handler = FutureOr<ResponseBody> Function(RequestOptions options);

class _Call {
  _Call(this.method, this.path, this.data);
  final String method;
  final String path;
  final Object? data;
}

class _Adapter implements HttpClientAdapter {
  _Adapter(this.handler);

  final _Handler handler;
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

ResponseBody _problem(int status, String code) =>
    _json(<String, Object?>{'code': code, 'title': code}, status);

ResponseBody _noContent() => ResponseBody.fromString('', 204);

const String _detailPath = '/api/v1/admin/users/u-luis';

class _Session extends SessionController {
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
      permissions: const <Permission>{Permission.usersRead},
      avatarArtworkId: null,
      memberSince: DateTime.utc(2026),
      trackCount: 0,
    ),
    permissions: const <Permission>{Permission.usersRead},
    rememberDevice: false,
    activeSessions: const [],
  );

  @override
  Future<void> refreshActiveSessions() async {}

  /// Cuántas veces se pidió releer rol y permisos propios (`/me/bootstrap`).
  int reloads = 0;

  /// Si se da, la recarga espera a este futuro (o falla con él).
  Future<void>? reloadGate;

  @override
  Future<void> reloadPermissions() async {
    reloads++;
    await reloadGate;
  }
}

class _Harness {
  _Harness(this.adapter, this.container);
  final _Adapter adapter;
  final ProviderContainer container;
}

Future<_Harness> _pump(
  WidgetTester tester,
  MeloraShell shell,
  _Handler handler, {
  Widget home = const AdminUserDetailScreen(userId: 'u-luis'),
  bool useRouter = false,
  List<Override> overrides = const <Override>[],
}) async {
  tester.view.physicalSize = shell == MeloraShell.mobile
      ? const Size(412, 2000)
      : const Size(1400, 2000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final _Adapter adapter = _Adapter(handler);
  final ProviderContainer container = ProviderContainer(
    overrides: [
      platformOverrideProvider.overrideWithValue(shell),
      playbackSchedulerProvider.overrideWithValue((_, _) {}),
      toastSchedulerProvider.overrideWithValue((_, _) {}),
      sessionControllerProvider.overrideWith(_Session.new),
      sessionDioProvider.overrideWithValue(Dio()..httpClientAdapter = adapter),
      ...overrides,
    ],
  );
  addTearDown(container.dispose);
  final ThemeData theme = shell == MeloraShell.mobile
      ? MeloraTheme.mobile()
      : MeloraTheme.desktop();
  await tester.pumpWidget(
    UncontrolledProviderScope(
      container: container,
      child: useRouter
          ? MaterialApp.router(
              theme: theme,
              routerConfig: GoRouter(
                routes: <RouteBase>[
                  GoRoute(path: '/', builder: (_, _) => home),
                  GoRoute(
                    path: Routes.adminUserPattern,
                    builder: (_, GoRouterState state) => AdminUserDetailScreen(
                      userId: state.pathParameters['userId']!,
                    ),
                  ),
                ],
              ),
            )
          : MaterialApp(theme: theme, home: home),
    ),
  );
  await tester.pumpAndSettle();
  return _Harness(adapter, container);
}

Switch _switch(WidgetTester tester) =>
    tester.widget<Switch>(find.byType(Switch));

void main() {
  group('AdminUsersRepository detalle y acciones', () {
    AdminUsersRepository repo(_Handler handler) =>
        AdminUsersRepository(Dio()..httpClientAdapter = _Adapter(handler));
    const String base = 'http://melora.test/';

    test('200 se lee con acciones, motivos y permisos', () async {
      final AdminUserDetailResult result = await repo(
        (_) => _json(_listenerDetail(revoked: <String>['downloads.request'])),
      ).fetchUser(baseUrl: base, userId: 'u-luis');
      final AdminUserDetail detail = (result as AdminUserDetailLoaded).detail;
      expect(detail.email, 'luis@melora.test');
      expect(detail.revokedPermissions, <String>['downloads.request']);
      expect(detail.action('disable').allowed, isTrue);
      expect(detail.action('delete').reason, 'users.not_available_yet');
      expect(detail.action('inventada').allowed, isFalse);
    });

    test('404, 403, 503 y cuerpo ilegible son resultados distintos', () async {
      Future<AdminUserDetailResult> get(ResponseBody body) =>
          repo((_) => body).fetchUser(baseUrl: base, userId: 'u-luis');
      expect(
        await get(_problem(404, 'users.not_found')),
        isA<AdminUserDetailNotFound>(),
      );
      expect(
        await get(_problem(403, 'auth.permission_denied')),
        isA<AdminUserDetailForbidden>(),
      );
      expect(
        await get(_problem(503, 'unavailable')),
        isA<AdminUserDetailUnavailable>(),
      );
      expect(
        await get(_json(<String, Object>{'nope': 1})),
        isA<AdminUserDetailFailure>(),
      );
    });

    test('204 es hecho y el rol viaja como listener/admin', () async {
      final _Adapter adapter = _Adapter((_) => _noContent());
      final AdminUsersRepository repository = AdminUsersRepository(
        Dio()..httpClientAdapter = adapter,
      );
      expect(
        await repository.changeRole(
          baseUrl: base,
          userId: 'u-luis',
          role: Role.admin,
        ),
        isA<AdminActionDone>(),
      );
      expect(adapter.calls.single.method, 'PUT');
      expect(adapter.calls.single.path, '$_detailPath/role');
      expect(adapter.calls.single.data, <String, Object>{'role': 'admin'});
    });

    test('cada error del servidor conserva estado y código', () async {
      final List<(String, int, String)> cases = <(String, int, String)>[
        ('disable', 403, 'users.target_is_self'),
        ('disable', 403, 'users.target_is_owner'),
        ('disable', 403, 'users.target_is_peer_admin'),
        ('disable', 403, 'auth.permission_denied'),
        ('disable', 409, 'users.target_disabled'),
        ('enable', 409, 'users.target_not_disabled'),
        ('enable', 404, 'users.not_found'),
        ('enable', 503, 'journal.unavailable'),
        ('disable', 503, 'unavailable'),
        ('role', 400, 'users.role_not_assignable'),
        ('permissions', 400, 'users.permission_not_revocable'),
        ('permissions', 403, 'users.permission_not_held'),
      ];
      for (final (String action, int status, String code) in cases) {
        final AdminUsersRepository repository = repo(
          (_) => _problem(status, code),
        );
        final AdminActionResult result = switch (action) {
          'disable' => await repository.disable(
            baseUrl: base,
            userId: 'u-luis',
          ),
          'enable' => await repository.enable(baseUrl: base, userId: 'u-luis'),
          'role' => await repository.changeRole(
            baseUrl: base,
            userId: 'u-luis',
            role: Role.admin,
          ),
          _ => await repository.setRevokedPermissions(
            baseUrl: base,
            userId: 'u-luis',
            revoked: const <String>[],
          ),
        };
        final AdminActionRejected rejected = result as AdminActionRejected;
        expect(rejected.status, status, reason: '$action $code');
        expect(rejected.code, code, reason: '$action $code');
      }
    });

    test('sin respuesta es fallo, no excepción', () async {
      final AdminUsersRepository repository = AdminUsersRepository(
        Dio()
          ..httpClientAdapter = _Adapter(
            (RequestOptions o) => throw DioException(requestOptions: o),
          ),
      );
      expect(
        await repository.disable(baseUrl: base, userId: 'u-luis'),
        isA<AdminActionFailure>(),
      );
    });
  });

  for (final (String name, MeloraShell shell) in <(String, MeloraShell)>[
    ('móvil', MeloraShell.mobile),
    ('escritorio', MeloraShell.desktop),
  ]) {
    group(name, () {
      testWidgets('Owner viendo a un oyente: controles habilitados (05)', (
        tester,
      ) async {
        await _pump(tester, shell, (_) => _json(_listenerDetail()));

        expect(
          find.text('luis@melora.test · Listener · joined Sep 2'),
          findsOne,
        );
        expect(_switch(tester).onChanged, isNotNull);
        expect(_switch(tester).value, isTrue);
        expect(
          tester.widget<Checkbox>(find.byType(Checkbox)).onChanged,
          isNotNull,
        );
        expect(find.text('Request downloads'), findsOneWidget);
        // Reset, Make owner y Delete vuelven «no disponible todavía».
        expect(
          find.text(AppStrings.adminUserNotAvailableYet),
          findsNWidgets(2),
        );
        expect(
          find.text('Only the owner can change another admin'),
          findsNothing,
        );
      });

      testWidgets('Admin viendo a otro Admin: deshabilitado con motivo (05b)', (
        tester,
      ) async {
        await _pump(tester, shell, (_) => _json(_peerAdminDetail()));

        const String why = 'Only the owner can change another admin';
        expect(_switch(tester).onChanged, isNull);
        expect(
          tester.widget<Checkbox>(find.byType(Checkbox)).onChanged,
          isNull,
        );
        // Nota arriba más el motivo en cada fila deshabilitada.
        expect(find.text(why), findsNWidgets(5));
      });

      testWidgets('la propia cuenta no tiene acciones habilitadas', (
        tester,
      ) async {
        await _pump(tester, shell, (_) => _json(_selfDetail()));

        expect(find.text('Luis (you)'), findsOneWidget);
        expect(_switch(tester).onChanged, isNull);
        expect(
          tester.widget<Checkbox>(find.byType(Checkbox)).onChanged,
          isNull,
        );
        expect(find.text("That's you"), findsWidgets);
      });

      testWidgets('desactivar: 204 refresca el detalle y la lista, y avisa', (
        tester,
      ) async {
        String status = 'active';
        final _Harness h = await _pump(tester, shell, (RequestOptions o) {
          if (o.method == 'POST') {
            status = 'disabled';
            return _noContent();
          }
          if (o.uri.path == '/api/v1/admin/users') {
            return _json(<String, Object?>{'users': <Object?>[]});
          }
          return _json(_listenerDetail(status: status));
        });
        h.container.listen(adminUsersProvider, (_, _) {});
        await tester.pumpAndSettle();

        await tester.tap(find.byType(Switch));
        await tester.pumpAndSettle();

        expect(h.adapter.count('POST', '$_detailPath/disable'), 1);
        expect(h.adapter.count('GET', _detailPath), 2);
        expect(h.adapter.count('GET', '/api/v1/admin/users'), 2);
        expect(_switch(tester).value, isFalse);
        expect(
          h.container.read(toastControllerProvider).message,
          AppStrings.adminUserDisabledToast,
        );
      });

      testWidgets('un cambio de acceso vuelve a pedir las invitaciones', (
        tester,
      ) async {
        String status = 'active';
        final _Harness h = await _pump(tester, shell, (RequestOptions o) {
          if (o.method == 'POST') {
            status = 'disabled';
            return _noContent();
          }
          if (o.uri.path == '/api/v1/admin/invitations') {
            return _json(<String, Object?>{'invitations': <Object?>[]});
          }
          if (o.uri.path == '/api/v1/admin/users') {
            return _json(<String, Object?>{'users': <Object?>[]});
          }
          return _json(_listenerDetail(status: status));
        });
        h.container.listen(adminInvitationsProvider, (_, _) {});
        await tester.pumpAndSettle();
        expect(h.adapter.count('GET', '/api/v1/admin/invitations'), 1);

        await tester.tap(find.byType(Switch));
        await tester.pumpAndSettle();

        expect(h.adapter.count('POST', '$_detailPath/disable'), 1);
        expect(h.adapter.count('GET', '/api/v1/admin/invitations'), 2);
      });

      testWidgets('un 409 refresca el detalle y deja el error en pantalla', (
        tester,
      ) async {
        String status = 'active';
        final _Harness h = await _pump(tester, shell, (RequestOptions o) {
          if (o.method == 'POST') {
            status = 'disabled';
            return _problem(409, 'users.target_disabled');
          }
          return _json(_listenerDetail(status: status));
        });

        await tester.tap(find.byType(Switch));
        await tester.pumpAndSettle();

        expect(h.adapter.count('GET', _detailPath), 2);
        expect(_switch(tester).value, isFalse);
        expect(
          find.textContaining(AppStrings.adminUserChangedElsewhere),
          findsOneWidget,
        );
      });

      testWidgets('promover con el diario caído deja un aviso persistente', (
        tester,
      ) async {
        final _Harness h = await _pump(tester, shell, (RequestOptions o) {
          if (o.method == 'PUT') {
            return _problem(503, 'journal.unavailable');
          }
          return _json(_listenerDetail());
        });

        await tester.tap(find.text('Admin'));
        await tester.pumpAndSettle();

        expect(h.adapter.count('PUT', '$_detailPath/role'), 1);
        expect(h.adapter.calls.last.data, <String, Object>{'role': 'admin'});
        expect(
          find.text(AppStrings.adminUserReason('journal.unavailable')),
          findsOneWidget,
        );
        // Un fallo no refresca ni finge éxito.
        expect(h.adapter.count('GET', _detailPath), 1);
        expect(h.container.read(toastControllerProvider).message, isNull);
      });

      testWidgets('el permiso envía el conjunto completo de revocados', (
        tester,
      ) async {
        final _Harness h = await _pump(
          tester,
          shell,
          (RequestOptions o) => o.method == 'PUT'
              ? _noContent()
              : _json(
                  _listenerDetail(
                    revoked: <String>['b.perm'],
                    revocable: <String>['downloads.request', 'b.perm'],
                  ),
                ),
        );

        await tester.tap(find.byType(Checkbox).first);
        await tester.pumpAndSettle();

        expect(
          h.adapter.calls.where((_Call c) => c.method == 'PUT').single.data,
          <String, Object>{
            'revoked': <String>['b.perm', 'downloads.request'],
          },
        );
      });

      testWidgets('mientras espera, el control muestra «Saving…» o gira', (
        tester,
      ) async {
        final Completer<ResponseBody> pending = Completer<ResponseBody>();
        await _pump(
          tester,
          shell,
          (RequestOptions o) =>
              o.method == 'POST' ? pending.future : _json(_listenerDetail()),
        );

        await tester.tap(find.byType(Switch));
        await tester.pump();

        expect(find.byType(Switch), findsNothing);
        expect(find.byType(CircularProgressIndicator), findsOneWidget);
        pending.complete(_noContent());
        await tester.pumpAndSettle();
      });
    });
  }

  testWidgets('escritorio: tocar una fila abre el panel junto a la tabla', (
    tester,
  ) async {
    await _pump(tester, MeloraShell.desktop, (RequestOptions o) {
      if (o.uri.path == '/api/v1/admin/users') {
        return _json(<String, Object?>{
          'users': <Object?>[
            <String, Object?>{
              'user_id': 'u-luis',
              'username': 'luis',
              'display_name': 'Luis',
              'role': 'listener',
              'status': 'active',
              'last_seen_at': null,
              'avatar_version': null,
              'is_self': false,
            },
          ],
        });
      }
      return o.uri.path == _detailPath
          ? _json(_listenerDetail())
          : ResponseBody.fromString('', 404);
    }, home: const AdminScreen(section: 'users'));

    expect(find.byType(AdminUserDetailPanel), findsNothing);
    await tester.tap(find.text('Luis'));
    await tester.pumpAndSettle();
    expect(find.byType(AdminUserDetailPanel), findsOneWidget);
    expect(find.text(AppStrings.adminUserAccountActive), findsOneWidget);
  });

  // C2b: el detalle se parece 1:1 a 05 / D05 (`docs/design/m24a-*.html`).
  _Handler listAndDetail() => (RequestOptions o) {
    if (o.uri.path == '/api/v1/admin/users') {
      return _json(<String, Object?>{
        'users': <Object?>[
          <String, Object?>{
            'user_id': 'u-luis',
            'username': 'luis',
            'display_name': 'Luis',
            'role': 'listener',
            'status': 'active',
            'last_seen_at': null,
            'avatar_version': null,
            'is_self': false,
          },
        ],
      });
    }
    return o.uri.path == _detailPath
        ? _json(_listenerDetail())
        : ResponseBody.fromString('', 404);
  };

  for (final (String, MeloraShell) shell in <(String, MeloraShell)>[
    ('móvil', MeloraShell.mobile),
    ('escritorio', MeloraShell.desktop),
  ]) {
    testWidgets('${shell.$1}: el avatar de cabecera es el grande de 64 px', (
      tester,
    ) async {
      await _pump(tester, shell.$2, (RequestOptions o) {
        return o.uri.path == _detailPath
            ? _json(_listenerDetail())
            : ResponseBody.fromString('', 404);
      });
      expect(tester.getSize(find.byType(AccountTile)), const Size(64, 64));
    });

    testWidgets('${shell.$1}: la cuenta tiene el mismo degradado en la lista '
        'y en el detalle', (tester) async {
      await _pump(
        tester,
        shell.$2,
        listAndDetail(),
        home: const AdminScreen(section: 'users'),
        useRouter: shell.$2 == MeloraShell.mobile,
      );
      await tester.tap(find.text('Luis'));
      await tester.pumpAndSettle();

      final List<AccountTile> tiles = tester
          .widgetList<AccountTile>(
            find.byType(AccountTile, skipOffstage: false),
          )
          .toList();
      final AccountTile inList = tiles.firstWhere((AccountTile t) => !t.isBig);
      final AccountTile inDetail = tiles.firstWhere((AccountTile t) => t.isBig);
      expect(inDetail.gradient, adminAvatarGradient('u-luis'));
      expect(inList.gradient, inDetail.gradient);
    });
  }

  testWidgets('escritorio: el panel mide 420 px como el .panel del CSS', (
    tester,
  ) async {
    await _pump(
      tester,
      MeloraShell.desktop,
      listAndDetail(),
      home: const AdminScreen(section: 'users'),
    );
    await tester.tap(find.text('Luis'));
    await tester.pumpAndSettle();

    expect(
      tester
          .getSize(find.byKey(const ValueKey<String>('admin-detail-panel')))
          .width,
      420,
    );
  });

  testWidgets('móvil: tocar una fila empuja la ruta del detalle', (
    tester,
  ) async {
    await _pump(
      tester,
      MeloraShell.mobile,
      (RequestOptions o) {
        if (o.uri.path == '/api/v1/admin/users') {
          return _json(<String, Object?>{
            'users': <Object?>[
              <String, Object?>{
                'user_id': 'u-luis',
                'username': 'luis',
                'display_name': 'Luis',
                'role': 'listener',
                'status': 'active',
                'last_seen_at': null,
                'avatar_version': null,
                'is_self': false,
              },
            ],
          });
        }
        return o.uri.path == _detailPath
            ? _json(_listenerDetail())
            : ResponseBody.fromString('', 404);
      },
      home: const AdminScreen(section: 'users'),
      useRouter: true,
    );

    await tester.tap(find.text('Luis'));
    await tester.pumpAndSettle();
    expect(find.byType(AdminUserDetailScreen), findsOneWidget);
    expect(find.text(AppStrings.adminUserAccountActive), findsOneWidget);
  });

  group('Reset password (M24a-4 C1b)', () {
    // Forma exacta que emite el servidor.
    const String link = 'http://melora.test/reset#R3TV-8KQM-2HXD-6WNP-4CJB';
    Map<String, Object?> issued({bool publicUrl = true}) => <String, Object?>{
      'link': link,
      'code': 'R3TV-8KQM-2HXD-6WNP-4CJB',
      'expires_at': DateTime.now()
          .toUtc()
          .add(const Duration(hours: 24, minutes: 1))
          .toIso8601String(),
      'link_uses_public_url': publicUrl,
    };
    Map<String, Object?> resettable() => <String, Object?>{
      ..._listenerDetail(),
      'actions': <String, Object?>{
        ...(_listenerDetail()['actions']! as Map<String, Object?>),
        'reset_password': _allowed(),
      },
    };
    const String resetPath = '$_detailPath/credential-reset';

    test(
      'el 201 se lee con link, code, expires_at y link_uses_public_url',
      () async {
        final AdminUsersRepository repository = AdminUsersRepository(
          Dio()..httpClientAdapter = _Adapter((_) => _json(issued(), 201)),
        );
        final CredentialResetResult result = await repository
            .issueCredentialReset(
              baseUrl: 'http://melora.test/',
              userId: 'u-luis',
              clientBaseUrl: 'http://melora.test/',
            );
        final IssuedCredentialReset reset =
            (result as CredentialResetIssued).reset;
        expect(reset.link, link);
        expect(reset.code, 'R3TV-8KQM-2HXD-6WNP-4CJB');
        expect(reset.linkUsesPublicUrl, isTrue);
        expect(reset.expiresAt.isAfter(DateTime.now()), isTrue);
      },
    );

    test(
      'envía client_base_url y distingue reauth, denegado y fallo',
      () async {
        Future<CredentialResetResult> call(_Adapter a) =>
            AdminUsersRepository(
              Dio()..httpClientAdapter = a,
            ).issueCredentialReset(
              baseUrl: 'http://melora.test/',
              userId: 'u-luis',
              clientBaseUrl: 'http://melora.test/',
            );
        final _Adapter first = _Adapter(
          (_) => _problem(403, 'auth.reauth_required'),
        );
        expect(await call(first), isA<CredentialResetReauthRequired>());
        expect(first.calls.single.method, 'POST');
        expect(first.calls.single.path, resetPath);
        expect(first.calls.single.data, <String, Object>{
          'client_base_url': 'http://melora.test',
        });
        final CredentialResetResult denied = await call(
          _Adapter((_) => _problem(409, 'users.target_disabled')),
        );
        expect((denied as CredentialResetDenied).status, 409);
        expect(denied.code, 'users.target_disabled');
        expect(
          await call(_Adapter((_) => _problem(503, 'unavailable'))),
          isA<CredentialResetFailure>(),
        );
      },
    );

    for (final MeloraShell shell in MeloraShell.values) {
      final bool isMobile = shell == MeloraShell.mobile;

      testWidgets('$shell: éxito enseña el enlace; Share solo en móvil', (
        tester,
      ) async {
        final List<String> shared = <String>[];
        final _Harness h = await _pump(
          tester,
          shell,
          (RequestOptions o) {
            if (o.uri.path == resetPath) {
              return _json(issued(publicUrl: false), 201);
            }
            return _json(resettable());
          },
          overrides: <Override>[
            linkSharerProvider.overrideWithValue(
              (String l) async => shared.add(l),
            ),
          ],
        );

        await tester.tap(find.text(AppStrings.adminUserResetPassword));
        await tester.pumpAndSettle();

        expect(find.text(link), findsOneWidget);
        expect(find.text(AppStrings.resetLinkNote('Luis')), findsOneWidget);
        expect(
          find.textContaining(
            'Single use. It expires in 24 hours. Send it to Luis',
          ),
          findsOneWidget,
        );
        expect(
          find.text(AppStrings.inviteLocalAddressHint('melora.test')),
          findsOneWidget,
        );
        expect(
          find.byKey(const ValueKey<String>('reset-copy-link')),
          findsOneWidget,
        );
        expect(
          find.byKey(const ValueKey<String>('reset-share')),
          isMobile ? findsOneWidget : findsNothing,
        );
        if (isMobile) {
          await tester.tap(find.byKey(const ValueKey<String>('reset-share')));
          await tester.pumpAndSettle();
          expect(shared, <String>[link]);
        }
        expect(h.adapter.count('POST', resetPath), 1);

        await tester.tap(find.byKey(const ValueKey<String>('reset-done')));
        await tester.pumpAndSettle();
        expect(find.text(link), findsNothing);
        // La ficha se refrescó tras emitir (E2).
        expect(h.adapter.count('GET', _detailPath), greaterThan(1));
      });

      testWidgets('$shell: auth.reauth_required abre la hoja y reintenta', (
        tester,
      ) async {
        int posts = 0;
        final _Harness h = await _pump(tester, shell, (RequestOptions o) {
          if (o.uri.path == resetPath) {
            posts++;
            return posts == 1
                ? _problem(403, 'auth.reauth_required')
                : _json(issued(), 201);
          }
          if (o.uri.path == '/api/v1/auth/reauth') {
            return _json(<String, Object?>{
              'reauthenticated_at': '2026-11-08T10:00:00Z',
              'fresh_for_seconds': 300,
            });
          }
          return _json(resettable());
        });

        await tester.tap(find.text(AppStrings.adminUserResetPassword));
        // El control gira mientras la hoja está abierta: no hay «settle».
        await tester.pump();
        await tester.pump(const Duration(seconds: 2));
        expect(find.text(AppStrings.reauthContinue), findsOneWidget);
        expect(find.text(link), findsNothing);

        // La hoja se ancla abajo: con 2000 px de alto queda fuera de alcance.
        tester.view.physicalSize = Size(isMobile ? 412 : 1400, 900);
        await tester.pump(const Duration(seconds: 1));
        await tester.enterText(find.byType(TextField), 'hunter2-correct');
        await tester.tap(find.text(AppStrings.reauthContinue));
        await tester.pumpAndSettle();

        expect(h.adapter.count('POST', resetPath), 2);
        expect(find.text(link), findsOneWidget);
      });

      testWidgets('$shell: cancelar la hoja de reauth no muestra nada', (
        tester,
      ) async {
        final _Harness h = await _pump(tester, shell, (RequestOptions o) {
          if (o.uri.path == resetPath) {
            return _problem(403, 'auth.reauth_required');
          }
          return _json(resettable());
        });
        await tester.tap(find.text(AppStrings.adminUserResetPassword));
        await tester.pump();
        await tester.pump(const Duration(seconds: 2));
        expect(find.text(AppStrings.reauthContinue), findsOneWidget);
        await tester.tapAt(const Offset(5, 5));
        await tester.pumpAndSettle();
        expect(h.adapter.count('POST', resetPath), 1);
        expect(find.text(link), findsNothing);
      });

      for (final (int, String) denial in <(int, String)>[
        (403, 'auth.permission_denied'),
        (403, 'users.target_is_self'),
        (403, 'users.target_is_owner'),
        (403, 'users.target_is_peer_admin'),
        (409, 'users.target_disabled'),
      ]) {
        testWidgets(
          '$shell: ${denial.$1} ${denial.$2} deja mensaje persistente',
          (tester) async {
            await _pump(tester, shell, (RequestOptions o) {
              if (o.uri.path == resetPath) {
                return _problem(denial.$1, denial.$2);
              }
              return _json(resettable());
            });
            await tester.tap(find.text(AppStrings.adminUserResetPassword));
            await tester.pumpAndSettle();
            expect(
              find.text(AppStrings.adminUserReason(denial.$2)),
              findsWidgets,
            );
            expect(find.text(link), findsNothing);
          },
        );
      }

      testWidgets(
        '$shell: 400 credential_reset.base_url_invalid tiene texto propio',
        (tester) async {
          await _pump(tester, shell, (RequestOptions o) {
            if (o.uri.path == resetPath) {
              return _problem(400, 'credential_reset.base_url_invalid');
            }
            return _json(resettable());
          });
          await tester.tap(find.text(AppStrings.adminUserResetPassword));
          await tester.pumpAndSettle();
          expect(find.text(AppStrings.adminResetBaseUrlInvalid), findsWidgets);
          expect(find.text(AppStrings.adminUserActionFailed), findsNothing);
          expect(find.text(link), findsNothing);
        },
      );

      testWidgets('$shell: un enlace mal formado no lanza ni enseña la nota', (
        tester,
      ) async {
        await _pump(tester, shell, (RequestOptions o) {
          if (o.uri.path == resetPath) {
            return _json(<String, Object?>{
              ...issued(publicUrl: false),
              'link': 'http://[bad#R3TV',
            }, 201);
          }
          return _json(resettable());
        });
        await tester.tap(find.text(AppStrings.adminUserResetPassword));
        await tester.pumpAndSettle();
        expect(tester.takeException(), isNull);
        expect(find.text('http://[bad#R3TV'), findsOneWidget);
        expect(
          find.textContaining(AppStrings.inviteLocalAddressHint('')),
          findsNothing,
        );
      });

      testWidgets('$shell: Admin viendo a otro Admin, fila deshabilitada', (
        tester,
      ) async {
        final _Harness h = await _pump(
          tester,
          shell,
          (RequestOptions o) => _json(_peerAdminDetail()),
        );
        expect(
          find.text('Only the owner can change another admin'),
          findsWidgets,
        );
        await tester.tap(find.text(AppStrings.adminUserResetPassword));
        await tester.pumpAndSettle();
        expect(h.adapter.count('POST', resetPath), 0);
      });
    }
  });

  group('Delete user (M24a-5 C1b)', () {
    Map<String, Object?> deletable() => <String, Object?>{
      ..._listenerDetail(),
      'actions': <String, Object?>{
        ...(_listenerDetail()['actions']! as Map<String, Object?>),
        'delete': _allowed(),
      },
    };
    Map<String, Object?> luisRow() => <String, Object?>{
      'user_id': 'u-luis',
      'username': 'luis',
      'display_name': 'Luis',
      'role': 'listener',
      'status': 'active',
      'last_seen_at': null,
      'avatar_version': null,
      'is_self': false,
    };
    const String listPath = '/api/v1/admin/users';
    final Finder confirm = find.byKey(
      const ValueKey<String>('delete-user-confirm'),
    );
    final Finder errorBanner = find.byKey(
      const ValueKey<String>('delete-user-error'),
    );

    Future<void> openConfirm(WidgetTester tester) async {
      await tester.tap(find.byIcon(Icons.more_horiz));
      await tester.pumpAndSettle();
      await tester.tap(find.text(AppStrings.adminUserDelete));
      await tester.pumpAndSettle();
    }

    for (final MeloraShell shell in MeloraShell.values) {
      testWidgets(
        '$shell: Done sale de la ficha y la lista refrescada no lo trae',
        (tester) async {
          bool deleted = false;
          final _Harness h = await _pump(
            tester,
            shell,
            (RequestOptions o) {
              if (o.method == 'DELETE' && o.uri.path == _detailPath) {
                deleted = true;
                return _noContent();
              }
              if (o.uri.path == listPath) {
                return _json(<String, Object?>{
                  'users': deleted ? <Object?>[] : <Object?>[luisRow()],
                });
              }
              return _json(deletable());
            },
            home: const AdminScreen(section: 'users'),
            useRouter: true,
          );

          await tester.tap(find.text('Luis'));
          await tester.pumpAndSettle();
          final int listReads = h.adapter.count('GET', listPath);
          await openConfirm(tester);
          expect(confirm, findsOneWidget);
          await tester.tap(confirm);
          await tester.pumpAndSettle();

          expect(h.adapter.count('DELETE', _detailPath), 1);
          expect(confirm, findsNothing);
          expect(find.byType(AdminUserDetailScreen), findsNothing);
          expect(find.text(AppStrings.adminUserAccountActive), findsNothing);
          expect(h.adapter.count('GET', listPath), greaterThan(listReads));
          expect(find.text('Luis'), findsNothing);
        },
      );

      testWidgets(
        '$shell: atras durante el borrado no cierra la hoja y la ficha '
        'sale una sola vez',
        (tester) async {
          final Completer<ResponseBody> pending = Completer<ResponseBody>();
          bool deleted = false;
          final _Harness h = await _pump(
            tester,
            shell,
            (RequestOptions o) {
              if (o.method == 'DELETE' && o.uri.path == _detailPath) {
                deleted = true;
                return pending.future;
              }
              if (o.uri.path == listPath) {
                return _json(<String, Object?>{
                  'users': deleted ? <Object?>[] : <Object?>[luisRow()],
                });
              }
              return _json(deletable());
            },
            home: const AdminScreen(section: 'users'),
            useRouter: true,
          );

          await tester.tap(find.text('Luis'));
          await tester.pumpAndSettle();
          await openConfirm(tester);
          await tester.tap(confirm);
          await tester.pump(const Duration(milliseconds: 100));

          await tester.binding.handlePopRoute();
          await tester.pump();
          expect(confirm, findsOneWidget);
          expect(h.adapter.count('DELETE', _detailPath), 1);

          pending.complete(_noContent());
          await tester.pumpAndSettle();

          expect(confirm, findsNothing);
          expect(find.byType(AdminUserDetailScreen), findsNothing);
          expect(find.byType(AdminScreen), findsOneWidget);
        },
      );

      testWidgets('$shell: ficha desmontada con el borrado en vuelo (sin '
          'reauth): avisa y cierra la hoja', (tester) async {
        final Completer<ResponseBody> pending = Completer<ResponseBody>();
        final ValueNotifier<bool> showDetail = ValueNotifier<bool>(true);
        addTearDown(showDetail.dispose);
        final _Harness h = await _pump(
          tester,
          shell,
          (RequestOptions o) {
            if (o.method == 'DELETE' && o.uri.path == _detailPath) {
              return pending.future;
            }
            return _json(deletable());
          },
          home: ValueListenableBuilder<bool>(
            valueListenable: showDetail,
            builder: (_, bool visible, _) => visible
                ? const AdminUserDetailScreen(userId: 'u-luis')
                : const SizedBox.shrink(),
          ),
        );
        await openConfirm(tester);
        await tester.tap(confirm);
        await tester.pump(const Duration(milliseconds: 100));

        showDetail.value = false;
        await tester.pump();
        expect(find.byType(AdminUserDetailScreen), findsNothing);
        expect(confirm, findsOneWidget);

        pending.complete(_noContent());
        await tester.pumpAndSettle();

        expect(confirm, findsNothing);
        expect(
          h.container.read(toastControllerProvider).message,
          AppStrings.deleteUserDoneToast('Luis'),
        );
      });

      testWidgets('$shell: ficha desmontada antes de la reauth: la hoja se '
          'cierra, la lista se vuelve a pedir y no se llama a onDeleted', (
        tester,
      ) async {
        int deletes = 0;
        int onDeletedCalls = 0;
        final Completer<ResponseBody> firstDelete = Completer<ResponseBody>();
        final ValueNotifier<bool> showDetail = ValueNotifier<bool>(true);
        addTearDown(showDetail.dispose);
        final _Harness h = await _pump(
          tester,
          shell,
          (RequestOptions o) {
            if (o.method == 'DELETE' && o.uri.path == _detailPath) {
              deletes++;
              return deletes == 1 ? firstDelete.future : _noContent();
            }
            if (o.uri.path == '/api/v1/auth/reauth') {
              return _json(<String, Object?>{
                'reauthenticated_at': '2026-11-08T10:00:00Z',
                'fresh_for_seconds': 300,
              });
            }
            if (o.uri.path == listPath) {
              return _json(<String, Object?>{
                'users': <Object?>[luisRow()],
              });
            }
            return _json(deletable());
          },
          useRouter: true,
          home: ValueListenableBuilder<bool>(
            valueListenable: showDetail,
            builder: (_, bool visible, _) => visible
                ? Scaffold(
                    body: SingleChildScrollView(
                      child: AdminUserDetailPanel(
                        userId: 'u-luis',
                        onDeleted: () => onDeletedCalls++,
                      ),
                    ),
                  )
                : const SizedBox.shrink(),
          ),
        );
        // La lista se mantiene viva para que invalidarla provoque la petición.
        final ProviderSubscription<Object?> listSubscription = h.container
            .listen(adminUsersProvider, (_, _) {});
        addTearDown(listSubscription.close);
        await tester.pump();
        final int listReads = h.adapter.count('GET', listPath);

        await openConfirm(tester);
        await tester.tap(confirm);
        await tester.pump(const Duration(milliseconds: 100));

        // La ficha se va con el primer DELETE en vuelo: la hoja de reauth se
        // abre después, con el contexto de la hoja de borrar.
        showDetail.value = false;
        await tester.pump();
        expect(find.byType(AdminUserDetailPanel), findsNothing);
        firstDelete.complete(_problem(403, 'auth.reauth_required'));
        await tester.pump();
        await tester.pump(const Duration(seconds: 2));
        expect(find.text(AppStrings.reauthContinue), findsOneWidget);

        await tester.pump(const Duration(seconds: 1));
        await tester.enterText(find.byType(TextField), 'hunter2-correct');
        await tester.tap(find.text(AppStrings.reauthContinue));
        await tester.pumpAndSettle();

        expect(h.adapter.count('DELETE', _detailPath), 2);
        expect(confirm, findsNothing);
        expect(h.adapter.count('GET', listPath), greaterThan(listReads));
        expect(onDeletedCalls, 0);
      });

      testWidgets('$shell: reauth_required abre la hoja y reintenta', (
        tester,
      ) async {
        int deletes = 0;
        final _Harness h = await _pump(tester, shell, (RequestOptions o) {
          if (o.method == 'DELETE' && o.uri.path == _detailPath) {
            deletes++;
            return deletes == 1
                ? _problem(403, 'auth.reauth_required')
                : _noContent();
          }
          if (o.uri.path == '/api/v1/auth/reauth') {
            return _json(<String, Object?>{
              'reauthenticated_at': '2026-11-08T10:00:00Z',
              'fresh_for_seconds': 300,
            });
          }
          return _json(deletable());
        }, useRouter: true);
        await openConfirm(tester);
        await tester.tap(confirm);
        await tester.pump();
        await tester.pump(const Duration(seconds: 2));
        expect(find.text(AppStrings.reauthContinue), findsOneWidget);

        tester.view.physicalSize = Size(
          shell == MeloraShell.mobile ? 412 : 1400,
          900,
        );
        await tester.pump(const Duration(seconds: 1));
        await tester.enterText(find.byType(TextField), 'hunter2-correct');
        await tester.tap(find.text(AppStrings.reauthContinue));
        await tester.pumpAndSettle();

        expect(h.adapter.count('DELETE', _detailPath), 2);
        expect(confirm, findsNothing);
      });

      testWidgets('$shell: cancelar la reauth deja el error en la hoja', (
        tester,
      ) async {
        final _Harness h = await _pump(tester, shell, (RequestOptions o) {
          if (o.method == 'DELETE') {
            return _problem(403, 'auth.reauth_required');
          }
          return _json(deletable());
        });
        await openConfirm(tester);
        await tester.tap(confirm);
        await tester.pump();
        await tester.pump(const Duration(seconds: 2));
        await tester.tapAt(const Offset(5, 5));
        await tester.pumpAndSettle();

        expect(h.adapter.count('DELETE', _detailPath), 1);
        expect(errorBanner, findsOneWidget);
        expect(find.text(AppStrings.deleteUserReauthCancelled), findsOneWidget);
      });

      testWidgets('$shell: last_owner deja el error en la hoja', (
        tester,
      ) async {
        final _Harness h = await _pump(tester, shell, (RequestOptions o) {
          if (o.method == 'DELETE') {
            return _problem(409, 'users.last_owner');
          }
          return _json(deletable());
        });
        await openConfirm(tester);
        await tester.tap(confirm);
        await tester.pumpAndSettle();

        expect(h.adapter.count('DELETE', _detailPath), 1);
        expect(errorBanner, findsOneWidget);
        expect(find.text(AppStrings.deleteUserLastOwner), findsOneWidget);
        expect(confirm, findsOneWidget);
      });

      testWidgets('$shell: delete no permitido no abre nada', (tester) async {
        final _Harness h = await _pump(
          tester,
          shell,
          (RequestOptions o) => _json(_listenerDetail()),
        );
        await tester.tap(find.byIcon(Icons.more_horiz));
        await tester.pumpAndSettle();
        await tester.tap(find.text(AppStrings.adminUserDelete));
        await tester.pumpAndSettle();

        expect(confirm, findsNothing);
        expect(h.adapter.count('DELETE', _detailPath), 0);
      });
    }
  });

  group('Make owner (M24a-6 C1)', () {
    const String transferPath = '$_detailPath/owner-transfer';
    Map<String, Object?> transferable() => <String, Object?>{
      ..._listenerDetail(),
      'role': 'admin',
      'actions': <String, Object?>{
        ...(_listenerDetail()['actions']! as Map<String, Object?>),
        'make_owner': _allowed(),
      },
    };
    final Finder confirm = find.byKey(
      const ValueKey<String>('make-owner-confirm'),
    );

    Future<_Harness> open(
      WidgetTester tester,
      MeloraShell shell,
      ResponseBody Function() transfer,
    ) async {
      final _Harness h = await _pump(
        tester,
        shell,
        (RequestOptions o) =>
            o.uri.path == transferPath ? transfer() : _json(transferable()),
      );
      await tester.tap(find.text(AppStrings.adminUserMakeOwner));
      await tester.pumpAndSettle();
      await tester.enterText(
        find.byKey(const ValueKey<String>('make-owner-password')),
        'pw',
      );
      await tester.tap(confirm);
      await tester.pumpAndSettle();
      return h;
    }

    for (final MeloraShell shell in MeloraShell.values) {
      testWidgets('$shell: 204 cierra la hoja, recarga detalle, lista y rol', (
        tester,
      ) async {
        final _Harness h = await open(tester, shell, _noContent);
        expect(h.adapter.count('POST', transferPath), 1);
        expect(
          h.adapter.calls.firstWhere((_Call c) => c.method == 'POST').data,
          <String, Object?>{'current_password': 'pw'},
        );
        expect(confirm, findsNothing);
        expect(
          (h.container.read(sessionControllerProvider.notifier) as _Session)
              .reloads,
          1,
        );
        expect(h.adapter.count('GET', _detailPath), 2);
      });

      testWidgets('$shell: 204 cierra la hoja aunque la recarga tarde', (
        tester,
      ) async {
        final Completer<void> gate = Completer<void>();
        final _Harness h = await _pump(
          tester,
          shell,
          (RequestOptions o) =>
              o.uri.path == transferPath ? _noContent() : _json(transferable()),
        );
        (h.container.read(sessionControllerProvider.notifier) as _Session)
                .reloadGate =
            gate.future;
        await tester.tap(find.text(AppStrings.adminUserMakeOwner));
        await tester.pumpAndSettle();
        await tester.enterText(
          find.byKey(const ValueKey<String>('make-owner-password')),
          'pw',
        );
        await tester.tap(confirm);
        await tester.pumpAndSettle();

        expect(confirm, findsNothing);
        expect(
          (h.container.read(sessionControllerProvider.notifier) as _Session)
              .reloads,
          1,
        );
        expect(
          h.container.read(toastControllerProvider).message,
          AppStrings.makeOwnerDoneToast('Luis'),
        );

        // Una recarga que acaba fallando no deja un error sin tratar.
        gate.completeError(StateError('bootstrap caído'));
        await tester.pumpAndSettle();
        expect(tester.takeException(), isA<StateError>());
        expect(confirm, findsNothing);
      });

      testWidgets('$shell: contraseña errónea se queda en el campo', (
        tester,
      ) async {
        final _Harness h = await open(
          tester,
          shell,
          () => _problem(403, 'auth.invalid_current_password'),
        );
        expect(confirm, findsOneWidget);
        expect(find.text(AppStrings.makeOwnerWrongPassword), findsOneWidget);
        expect(
          (h.container.read(sessionControllerProvider.notifier) as _Session)
              .reloads,
          0,
        );
        expect(
          h.container.read(sessionControllerProvider).phase,
          ConnectionPhase.authenticated,
        );
      });

      testWidgets('$shell: 409 deja su mensaje en la hoja', (tester) async {
        await open(
          tester,
          shell,
          () => _problem(409, 'users.target_not_active_admin'),
        );
        expect(find.text(AppStrings.makeOwnerNotActiveAdmin), findsOneWidget);
        expect(confirm, findsOneWidget);
      });

      testWidgets('$shell: 409 con código desconocido cae en el genérico', (
        tester,
      ) async {
        await open(tester, shell, () => _problem(409, 'users.algo_nuevo'));
        expect(find.text(AppStrings.adminUserActionFailed), findsOneWidget);
        expect(find.text(AppStrings.makeOwnerNotActiveAdmin), findsNothing);
        expect(confirm, findsOneWidget);
      });

      testWidgets('$shell: 429 deja su aviso en la hoja', (tester) async {
        await open(tester, shell, () => _problem(429, 'rate_limited'));
        expect(find.text(AppStrings.makeOwnerRateLimited), findsOneWidget);
        expect(confirm, findsOneWidget);
      });

      testWidgets('$shell: Listener, la fila dice por qué no puede ser owner', (
        tester,
      ) async {
        await _pump(
          tester,
          shell,
          (RequestOptions o) => _json(<String, Object?>{
            ..._listenerDetail(),
            'actions': <String, Object?>{
              ...(_listenerDetail()['actions']! as Map<String, Object?>),
              'make_owner': _denied('users.target_not_active_admin'),
            },
          }),
        );
        expect(find.text(AppStrings.makeOwnerNotActiveAdmin), findsOneWidget);
      });

      testWidgets('$shell: 503 deja su mensaje en la hoja', (tester) async {
        await open(tester, shell, () => _problem(503, 'journal.unavailable'));
        expect(find.text(AppStrings.makeOwnerUnavailable), findsOneWidget);
        expect(confirm, findsOneWidget);
      });
    }
  });
}
