// M24a-3 C1: «Pending invites» de «Users and access» (marcos 01 / 03 y D01 /
// D03), su detalle y revocar. Los cuerpos tienen la forma que emite el servidor
// (`GET /admin/invitations`, contrato en `m24a-users.md` §4.3) y pasan por
// `fromJson` real.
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
import 'package:melora_client/app/theme/app_colors.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/admin_invitations_repository.dart';
import 'package:melora_client/data/api/auth_repository.dart'
    show sessionDioProvider;
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/features/admin/admin_invitation_detail.dart';
import 'package:melora_client/features/admin/admin_screen.dart';
import 'package:melora_client/features/profile/sub_page.dart';
import 'package:melora_client/state/admin_users.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/melora_sheet.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

const String _createdAt = '2026-11-04T18:12:00Z';

Map<String, Object?> _invitation(
  String id,
  String role,
  String createdBy,
  Duration expiresIn,
) => <String, Object?>{
  'id': id,
  'role': role,
  'created_by': <String, Object?>{
    'user_id': 'u-$createdBy',
    'display_name': createdBy,
  },
  'created_at': _createdAt,
  'expires_at': DateTime.now().toUtc().add(expiresIn).toIso8601String(),
  'link_base_url': 'https://music.melora.io',
};

Map<String, Object?> _usersBody() => <String, Object?>{
  'users': <Object?>[
    <String, Object?>{
      'user_id': 'u-joel',
      'username': 'joel',
      'display_name': 'Joel',
      'role': 'owner',
      'status': 'active',
      'last_seen_at': null,
      'avatar_version': null,
      'is_self': true,
    },
  ],
};

typedef _Handler = FutureOr<ResponseBody> Function(RequestOptions options);

ResponseBody _json(Object body, [int status = 200]) => ResponseBody.fromString(
  jsonEncode(body),
  status,
  headers: <String, List<String>>{
    Headers.contentTypeHeader: <String>['application/json'],
  },
);

class _Call {
  _Call(this.method, this.path);
  final String method;
  final String path;
}

class _Adapter implements HttpClientAdapter {
  _Adapter(this.handler);

  final _Handler handler;
  final List<_Call> calls = <_Call>[];

  int count(String method, String path) =>
      calls.where((_Call c) => c.method == method && c.path == path).length;

  int get listRequests => count('GET', '/api/v1/admin/invitations');

  @override
  void close({bool force = false}) {}

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    calls.add(_Call(options.method, options.uri.path));
    return handler(options);
  }
}

/// Dos invitaciones, la más reciente primero; las revocadas dejan de salir.
class _Server {
  final Set<String> revoked = <String>{};
  int deleteStatus = 204;

  _Handler get handler => (RequestOptions o) {
    if (o.uri.path == '/api/v1/admin/users') {
      return _json(_usersBody());
    }
    if (o.uri.path == '/api/v1/admin/invitations') {
      return _json(<String, Object?>{
        'invitations': <Object?>[
          if (!revoked.contains('i-user'))
            _invitation(
              'i-user',
              'listener',
              'joel',
              const Duration(days: 6, hours: 1),
            ),
          if (!revoked.contains('i-admin'))
            _invitation(
              'i-admin',
              'admin',
              'marta',
              const Duration(hours: 23, minutes: 30),
            ),
        ],
      });
    }
    if (o.method == 'DELETE' &&
        o.uri.path.startsWith('/api/v1/admin/invitations/')) {
      if (deleteStatus == 204) {
        revoked.add(o.uri.pathSegments.last);
        return ResponseBody.fromString('', 204);
      }
      return _json(<String, Object?>{'code': 'invitations.not_found'}, 404);
    }
    return ResponseBody.fromString('', 404);
  };
}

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

const Set<Permission> _manager = <Permission>{
  Permission.usersRead,
  Permission.invitationsManage,
};

class _Harness {
  _Harness(this.adapter, this.container, this.server);
  final _Adapter adapter;
  final ProviderContainer container;
  final _Server server;

  String? get toast => container.read(toastControllerProvider).message;
}

Future<_Harness> _pump(
  WidgetTester tester,
  MeloraShell shell, {
  Set<Permission> permissions = _manager,
  _Server? server,
  Widget home = const AdminScreen(section: 'users'),
}) async {
  tester.view.physicalSize = shell == MeloraShell.mobile
      ? const Size(412, 2000)
      : const Size(1400, 2000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final _Server fake = server ?? _Server();
  final _Adapter adapter = _Adapter(fake.handler);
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
  final GoRouter router = GoRouter(
    routes: <RouteBase>[
      GoRoute(path: '/', builder: (_, _) => home),
      GoRoute(
        path: Routes.adminInvitationPattern,
        builder: (_, GoRouterState state) => AdminInvitationDetailScreen(
          invitationId: state.pathParameters['invitationId']!,
        ),
      ),
    ],
  );
  addTearDown(router.dispose);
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
  return _Harness(adapter, container, fake);
}

/// El rótulo sin importar las mayúsculas: las tarjetas y los grupos lo ponen
/// en versalitas.
Finder get _pendingInvitesLabel => find.byWidgetPredicate(
  (Widget w) =>
      w is Text &&
      w.data?.toLowerCase() == AppStrings.adminPendingInvites.toLowerCase(),
);

Finder get _revokeButton =>
    find.widgetWithText(SubPageAction, AppStrings.adminInviteRevoke);
Finder get _confirmRow =>
    find.widgetWithText(SheetRow, AppStrings.adminInviteRevoke);

/// Abre la invitación de usuario: ruta en móvil, panel en escritorio.
Future<void> _openUserInvite(WidgetTester tester) async {
  await tester.tap(find.text(AppStrings.adminInviteTitleUser));
  await tester.pumpAndSettle();
}

void main() {
  group('AppStrings.adminInviteExpiresIn', () {
    final DateTime now = DateTime.utc(2026, 11, 4, 12);

    String at(Duration left) =>
        AppStrings.adminInviteExpiresIn(now.add(left), now);

    test('días, horas y minutos', () {
      expect(at(const Duration(days: 6, hours: 1)), 'in 6 days');
      expect(at(const Duration(days: 7)), 'in 7 days');
      expect(at(const Duration(days: 1, hours: 3)), 'in 1 day');
      expect(at(const Duration(hours: 23, minutes: 59)), 'in 23 h');
      expect(at(const Duration(hours: 1)), 'in 1 h');
      expect(at(const Duration(minutes: 59)), 'in 59 min');
      expect(at(const Duration(minutes: 1)), 'in 1 min');
    });

    test('menos de un minuto o reloj adelantado no dan cifras negativas', () {
      expect(at(const Duration(seconds: 30)), 'in under a minute');
      expect(at(Duration.zero), 'in under a minute');
      expect(at(const Duration(hours: -3)), 'in under a minute');
    });

    test('la fecha de creación es «Nov 4, 18:12» con ceros a la izquierda', () {
      expect(
        AppStrings.adminInviteCreatedAt(DateTime(2026, 11, 4, 18, 12)),
        'Nov 4, 18:12',
      );
      expect(
        AppStrings.adminInviteCreatedAt(DateTime(2026, 1, 9, 7, 5)),
        'Jan 9, 07:05',
      );
    });
  });

  group('AdminInvitationsRepository', () {
    Future<PendingInvitationsResult> fetch(_Handler handler) {
      return AdminInvitationsRepository(
        Dio()..httpClientAdapter = _Adapter(handler),
      ).fetchPending(baseUrl: 'http://melora.test/');
    }

    test('lee la forma del servidor', () async {
      final PendingInvitationsResult result = await fetch(_Server().handler);
      final List<PendingInvitation> list =
          (result as PendingInvitationsLoaded).invitations;
      expect(list.map((PendingInvitation i) => i.id), <String>[
        'i-user',
        'i-admin',
      ]);
      expect(list[0].role, Role.listener);
      expect(list[0].createdByName, 'joel');
      expect(list[1].role, Role.admin);
      expect(list[0].createdAt, DateTime.parse(_createdAt));
    });

    test('403, 503 y cuerpo ilegible son resultados distintos', () async {
      expect(
        await fetch((_) => _json(<String, Object>{'code': 'x'}, 403)),
        isA<PendingInvitationsForbidden>(),
      );
      expect(
        await fetch((_) => _json(<String, Object>{'code': 'unavailable'}, 503)),
        isA<PendingInvitationsUnavailable>(),
      );
      expect(
        await fetch((_) => _json(<String, Object>{'nope': 1})),
        isA<PendingInvitationsFailure>(),
      );
    });
  });

  for (final (String name, MeloraShell shell) in <(String, MeloraShell)>[
    ('móvil', MeloraShell.mobile),
    ('escritorio', MeloraShell.desktop),
  ]) {
    group(name, () {
      testWidgets('la sección sale con su cifra, títulos y caducidades', (
        tester,
      ) async {
        await _pump(tester, shell);

        // Etiqueta de la tarjeta y título del grupo (en mayúsculas en móvil).
        expect(_pendingInvitesLabel, findsNWidgets(2));
        expect(find.text(AppStrings.adminInviteTitleUser), findsOneWidget);
        expect(find.text(AppStrings.adminInviteTitleAdmin), findsOneWidget);
        // `listener` se enseña como «User», no como «Listener».
        expect(find.text(AppStrings.adminInviteTagUser), findsOneWidget);
        expect(find.text(AppStrings.adminInviteTagAdmin), findsOneWidget);
        expect(find.text('Listener'), findsNothing);
        final String joel = shell == MeloraShell.mobile
            ? 'Created by joel · expires in 6 days'
            : 'joel · expires in 6 days';
        final String marta = shell == MeloraShell.mobile
            ? 'Created by marta · expires in 23 h'
            : 'marta · expires in 23 h';
        expect(find.text(joel), findsOneWidget);
        expect(find.text(marta), findsOneWidget);
        // Tarjeta de estadísticas: 1 cuenta y 2 invitaciones, esta en ámbar.
        expect(find.text('1'), findsOneWidget);
        final Finder count = find.text('2');
        expect(count, findsOneWidget);
        expect(tester.widget<Text>(count).style?.color, AppColors.warningLight);
        // El orden del servidor (más reciente primero) se respeta.
        expect(
          tester.getTopLeft(find.text(AppStrings.adminInviteTitleUser)).dy,
          lessThan(
            tester.getTopLeft(find.text(AppStrings.adminInviteTitleAdmin)).dy,
          ),
        );
      });

      testWidgets('sin invitations.manage no se pide ni se enseña nada', (
        tester,
      ) async {
        final _Harness h = await _pump(
          tester,
          shell,
          permissions: const <Permission>{Permission.usersRead},
        );

        expect(h.adapter.listRequests, 0);
        expect(find.text(AppStrings.adminInviteTitleUser), findsNothing);
        expect(_pendingInvitesLabel, findsNothing);
        expect(find.text('1'), findsOneWidget);
      });

      testWidgets('si las invitaciones fallan, las cuentas siguen y se dice', (
        tester,
      ) async {
        final _Harness h = await _pump(tester, shell, server: _BrokenInvites());

        expect(find.text('Joel (you)'), findsOneWidget);
        expect(find.text(AppStrings.adminInviteLoadFailed), findsOneWidget);
        expect(find.text(AppStrings.adminUsersRetry), findsOneWidget);
        expect(h.adapter.listRequests, 1);
      });

      testWidgets('el detalle muestra cada fila y la nota del enlace', (
        tester,
      ) async {
        await _pump(tester, shell);
        await _openUserInvite(tester);

        expect(find.text(AppStrings.adminInviteDetailTitle), findsWidgets);
        expect(find.text(AppStrings.adminUserRole), findsOneWidget);
        expect(find.text(AppStrings.adminInviteCreatedBy), findsOneWidget);
        expect(find.text(AppStrings.adminInviteCreatedRow), findsOneWidget);
        expect(find.text(AppStrings.adminInviteExpires), findsOneWidget);
        expect(find.text('joel'), findsWidgets);
        expect(
          find.text(
            AppStrings.adminInviteCreatedAt(DateTime.parse(_createdAt)),
          ),
          findsOneWidget,
        );
        expect(find.text('in 6 days'), findsOneWidget);
        expect(find.text(AppStrings.adminInviteLinkNote), findsOneWidget);
        expect(_revokeButton, findsOneWidget);
      });

      testWidgets('revocar pide confirmación y no llama antes', (tester) async {
        final _Harness h = await _pump(tester, shell);
        await _openUserInvite(tester);

        await tester.tap(_revokeButton);
        await tester.pumpAndSettle();

        expect(_confirmRow, findsOneWidget);
        expect(
          find.text(AppStrings.adminInviteRevokeConfirmTitle),
          findsOneWidget,
        );
        expect(
          h.adapter.count('DELETE', '/api/v1/admin/invitations/i-user'),
          0,
        );
      });

      testWidgets('204: refresca la lista, vuelve a ella y avisa', (
        tester,
      ) async {
        final _Harness h = await _pump(tester, shell);
        await _openUserInvite(tester);
        final int before = h.adapter.listRequests;

        await tester.tap(_revokeButton);
        await tester.pumpAndSettle();
        await tester.tap(_confirmRow);
        await tester.pumpAndSettle();

        expect(
          h.adapter.count('DELETE', '/api/v1/admin/invitations/i-user'),
          1,
        );
        expect(
          h.adapter.listRequests,
          greaterThan(before),
          reason: 'tras el 204 la lista debe volver a pedirse',
        );
        expect(h.toast, AppStrings.adminInviteRevokedToast);
        // Ya en la lista: la revocada no está, la otra sí, y el detalle se fue.
        expect(find.text(AppStrings.adminInviteTitleUser), findsNothing);
        expect(find.text(AppStrings.adminInviteTitleAdmin), findsOneWidget);
        expect(find.text(AppStrings.adminInviteLinkNote), findsNothing);
        expect(find.text('1'), findsNWidgets(2));
      });

      testWidgets('404: refresca la lista y lo dice con texto propio', (
        tester,
      ) async {
        final _Server server = _Server();
        final _Harness h = await _pump(tester, shell, server: server);
        await _openUserInvite(tester);
        final int before = h.adapter.listRequests;
        server.deleteStatus = 404;
        server.revoked.add('i-user');

        await tester.tap(_revokeButton);
        await tester.pumpAndSettle();
        await tester.tap(_confirmRow);
        await tester.pumpAndSettle();

        expect(h.adapter.listRequests, greaterThan(before));
        expect(find.text(AppStrings.adminInviteGone), findsOneWidget);
        // No se anuncia éxito, y no queda nada que revocar.
        expect(h.toast, isNull);
        expect(_revokeButton, findsNothing);
      });

      testWidgets('otro error deja marca persistente y no toca la lista', (
        tester,
      ) async {
        final _Harness h = await _pump(tester, shell, server: _FailingDelete());
        await _openUserInvite(tester);
        final int before = h.adapter.listRequests;

        await tester.tap(_revokeButton);
        await tester.pumpAndSettle();
        await tester.tap(_confirmRow);
        await tester.pumpAndSettle();

        expect(find.text(AppStrings.adminInviteRevokeFailed), findsOneWidget);
        expect(h.toast, isNull);
        expect(h.adapter.listRequests, before);
        // Sigue pudiéndose reintentar.
        expect(_revokeButton, findsOneWidget);
      });
    });
  }

  testWidgets('la espera de revocar se dice con texto, no parece fallo', (
    tester,
  ) async {
    final Completer<ResponseBody> pending = Completer<ResponseBody>();
    final _Harness h = await _pump(
      tester,
      MeloraShell.mobile,
      server: _PendingDelete(pending),
    );
    await _openUserInvite(tester);

    await tester.tap(_revokeButton);
    await tester.pumpAndSettle();
    await tester.tap(_confirmRow);
    await tester.pump();

    expect(
      find.widgetWithText(SubPageAction, AppStrings.adminInviteRevoking),
      findsOneWidget,
    );
    expect(find.text(AppStrings.adminInviteRevokeFailed), findsNothing);
    pending.complete(ResponseBody.fromString('', 204));
    await tester.pumpAndSettle();
    expect(h.toast, AppStrings.adminInviteRevokedToast);
  });

  group('detalle móvil cuando la lista no cargó (B3)', () {
    Future<_Harness> detail(
      WidgetTester tester,
      _Server server, {
      String id = 'i-user',
    }) => _pump(
      tester,
      MeloraShell.mobile,
      server: server,
      home: AdminInvitationDetailScreen(invitationId: id),
    );

    testWidgets('prohibido: mensaje propio, sin reintento ni «ya no existe»', (
      tester,
    ) async {
      await detail(tester, _InvitesStatus(403));
      expect(find.text(AppStrings.adminInviteForbidden), findsOneWidget);
      expect(find.text(AppStrings.adminInviteGone), findsNothing);
      expect(find.text(AppStrings.adminUsersRetry), findsNothing);
    });

    for (final int status in <int>[500, 503]) {
      testWidgets('fallo $status: error persistente con reintento', (
        tester,
      ) async {
        final _Server server = _InvitesStatus(status);
        final _Harness h = await detail(tester, server);
        expect(find.text(AppStrings.adminInviteLoadFailed), findsOneWidget);
        expect(find.text(AppStrings.adminInviteGone), findsNothing);
        final int before = h.adapter.listRequests;
        await tester.tap(find.text(AppStrings.adminUsersRetry));
        await tester.pumpAndSettle();
        expect(h.adapter.listRequests, greaterThan(before));
      });
    }

    testWidgets('lista cargada sin esa invitación: «ya no existe»', (
      tester,
    ) async {
      await detail(tester, _Server(), id: 'i-nope');
      expect(find.text(AppStrings.adminInviteGone), findsOneWidget);
      expect(find.text(AppStrings.adminInviteLoadFailed), findsNothing);
      expect(find.text(AppStrings.adminInviteForbidden), findsNothing);
    });
  });

  group('la lista se vuelve a pedir al entrar (E1)', () {
    Widget home() => Scaffold(
      body: Consumer(
        builder: (context, ref, _) {
          // Mantiene vivo el proveedor, como haría cualquier otra pantalla.
          ref.watch(adminInvitationsProvider);
          return TextButton(
            onPressed: () => Navigator.of(context).push(
              MaterialPageRoute<void>(
                builder: (_) => const AdminScreen(section: 'users'),
              ),
            ),
            child: const Text('open-users'),
          );
        },
      ),
    );

    testWidgets('con el proveedor vivo, entrar pide de nuevo', (tester) async {
      final _Harness h = await _pump(tester, MeloraShell.mobile, home: home());
      expect(h.adapter.listRequests, 1);

      await tester.tap(find.text('open-users'));
      await tester.pumpAndSettle();

      expect(h.adapter.listRequests, 2);
      expect(find.text(AppStrings.adminInviteTitleUser), findsOneWidget);
    });

    testWidgets('en frío entra con una sola petición', (tester) async {
      final _Harness h = await _pump(tester, MeloraShell.mobile);
      expect(h.adapter.listRequests, 1);
    });
  });
}

class _BrokenInvites extends _Server {
  @override
  _Handler get handler =>
      (RequestOptions o) => o.uri.path.endsWith('/invitations')
      ? _json(<String, Object>{'code': 'unavailable'}, 503)
      : super.handler(o);
}

class _InvitesStatus extends _Server {
  _InvitesStatus(this.status);

  final int status;

  @override
  _Handler get handler =>
      (RequestOptions o) => o.uri.path.endsWith('/invitations')
      ? _json(<String, Object>{'code': 'x'}, status)
      : super.handler(o);
}

class _FailingDelete extends _Server {
  @override
  _Handler get handler =>
      (RequestOptions o) => o.method == 'DELETE'
      ? _json(<String, Object>{'code': 'unavailable'}, 500)
      : super.handler(o);
}

class _PendingDelete extends _Server {
  _PendingDelete(this.pending);

  final Completer<ResponseBody> pending;

  @override
  _Handler get handler => (RequestOptions o) {
    if (o.method == 'DELETE') {
      revoked.add(o.uri.pathSegments.last);
      return pending.future;
    }
    return super.handler(o);
  };
}
