// M24a-2 C1: la lista de cuentas de «Users and access» es la del servidor
// (`GET /admin/users`), no la del mock de M0. El JSON de aquí tiene la forma
// que emite el servidor, con `fromJson` real.
library;

import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter/foundation.dart' show listEquals;
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/admin_users_repository.dart';
import 'package:melora_client/data/api/auth_repository.dart'
    show sessionDioProvider;
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/features/admin/admin_screen.dart';
import 'package:melora_client/features/profile/profile_screen.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

final Uint8List _png = base64Decode(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA'
  '60e6kgAAAABJRU5ErkJggg==',
);

/// Lo que emite el servidor, ya ordenado: Owner, Admin, Listener, activos
/// antes que desactivados.
Map<String, Object?> _usersBody() => <String, Object?>{
  'users': <Object?>[
    <String, Object?>{
      'user_id': 'u-joel',
      'username': 'joel',
      'display_name': 'Joel',
      'role': 'owner',
      'status': 'active',
      'last_seen_at': DateTime.now()
          .toUtc()
          .subtract(const Duration(seconds: 5))
          .toIso8601String(),
      'avatar_version': null,
      'is_self': true,
    },
    <String, Object?>{
      'user_id': 'u-marta',
      'username': 'marta',
      'display_name': 'Marta',
      'role': 'admin',
      'status': 'active',
      'last_seen_at': DateTime.now()
          .toUtc()
          .subtract(const Duration(hours: 2, minutes: 5))
          .toIso8601String(),
      'avatar_version': 'v7',
      'is_self': false,
    },
    <String, Object?>{
      'user_id': 'u-luis',
      'username': 'luis',
      'display_name': 'Luis',
      'role': 'listener',
      'status': 'disabled',
      'last_seen_at': null,
      'avatar_version': null,
      'is_self': false,
    },
  ],
};

typedef _Handler = FutureOr<ResponseBody> Function(RequestOptions options);

class _Adapter implements HttpClientAdapter {
  _Adapter(this.handler);

  final _Handler handler;
  final List<String> paths = <String>[];

  @override
  void close({bool force = false}) {}

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    paths.add(options.uri.path);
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

_Handler _okServer() => (RequestOptions options) {
  if (options.uri.path == '/api/v1/admin/users') {
    return _json(_usersBody());
  }
  if (options.uri.path == '/api/v1/users/u-marta/avatar') {
    return ResponseBody.fromBytes(_png, 200);
  }
  return ResponseBody.fromString('', 404);
};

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
}

Future<_Adapter> _pump(
  WidgetTester tester,
  MeloraShell shell,
  _Handler handler, {
  Widget home = const AdminScreen(section: 'users'),
  bool settle = true,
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
  group('AdminUsersRepository', () {
    Future<AdminUsersResult> fetch(_Handler handler) {
      return AdminUsersRepository(
        Dio()..httpClientAdapter = _Adapter(handler),
      ).fetchUsers(baseUrl: 'http://melora.test/');
    }

    test('lee la forma del servidor, con nulos y desactivados', () async {
      final AdminUsersResult result = await fetch((_) => _json(_usersBody()));
      final List<AdminUserSummary> users = (result as AdminUsersLoaded).users;
      expect(users.map((AdminUserSummary u) => u.userId), <String>[
        'u-joel',
        'u-marta',
        'u-luis',
      ]);
      expect(users[0].role, Role.owner);
      expect(users[0].isSelf, isTrue);
      expect(users[0].avatarVersion, isNull);
      expect(users[1].avatarVersion, 'v7');
      expect(users[2].isDisabled, isTrue);
      expect(users[2].lastSeenAt, isNull);
    });

    test('403, 503 y cuerpo ilegible son resultados distintos', () async {
      expect(
        await fetch((_) => _json(<String, Object>{'code': 'x'}, 403)),
        isA<AdminUsersForbidden>(),
      );
      expect(
        await fetch((_) => _json(<String, Object>{'code': 'unavailable'}, 503)),
        isA<AdminUsersUnavailable>(),
      );
      expect(
        await fetch((_) => _json(<String, Object>{'nope': 1})),
        isA<AdminUsersFailure>(),
      );
    });

    test('la foto ajena: 404 es «sin foto» y un 503 se propaga', () async {
      final AdminUsersRepository repository = AdminUsersRepository(
        Dio()
          ..httpClientAdapter = _Adapter(
            (RequestOptions o) => o.uri.path.contains('u-none')
                ? ResponseBody.fromString('', 404)
                : ResponseBody.fromString('', 503),
          ),
      );
      expect(
        await repository.fetchAvatar(
          baseUrl: 'http://melora.test',
          userId: 'u-none',
        ),
        isNull,
      );
      await expectLater(
        repository.fetchAvatar(baseUrl: 'http://melora.test', userId: 'u-x'),
        throwsA(isA<DioException>()),
      );
    });
  });

  for (final (String name, MeloraShell shell) in <(String, MeloraShell)>[
    ('móvil', MeloraShell.mobile),
    ('escritorio', MeloraShell.desktop),
  ]) {
    group(name, () {
      testWidgets('enseña las cuentas reales en el orden del servidor', (
        tester,
      ) async {
        await _pump(tester, shell, _okServer());

        // «(you)» solo en la propia; roles por `roleLabel`; desactivada marcada.
        expect(find.text('Joel (you)'), findsOneWidget);
        expect(find.text('Marta'), findsOneWidget);
        expect(find.text('Luis'), findsOneWidget);
        expect(find.text(AppStrings.roleLabel(Role.owner)), findsOneWidget);
        expect(find.text(AppStrings.roleLabel(Role.admin)), findsOneWidget);
        expect(find.text(AppStrings.adminUserDisabled), findsOneWidget);
        // Orden del servidor, no alfabético ni el del mock.
        final double joel = tester.getTopLeft(find.text('Joel (you)')).dy;
        final double marta = tester.getTopLeft(find.text('Marta')).dy;
        final double luis = tester.getTopLeft(find.text('Luis')).dy;
        expect(joel, lessThan(marta));
        expect(marta, lessThan(luis));
        // Nada del mock de M0 ni de la sección de invitaciones (M24a-3).
        expect(find.textContaining('melora.io'), findsNothing);
        expect(find.text(AppStrings.adminInvitations), findsNothing);
        expect(find.text(AppStrings.adminInvited), findsNothing);
        expect(find.text(AppStrings.adminUsersInvite), findsNothing);
        // Cifra real.
        expect(find.text('3'), findsOneWidget);
      });

      testWidgets('la foto sale solo si hay versión', (tester) async {
        final _Adapter adapter = await _pump(tester, shell, _okServer());
        expect(
          adapter.paths.where((String p) => p.endsWith('/avatar')),
          <String>['/api/v1/users/u-marta/avatar'],
        );
        expect(
          find.byWidgetPredicate((Widget w) {
            if (w is! Image) return false;
            final ImageProvider p = w.image;
            final ImageProvider inner = p is ResizeImage ? p.imageProvider : p;
            return inner is MemoryImage && listEquals(inner.bytes, _png);
          }),
          findsOneWidget,
        );
      });

      testWidgets('cargando no parece vacío ni fallo', (tester) async {
        final Completer<ResponseBody> pending = Completer<ResponseBody>();
        bool isFirstRequest = true;
        await _pump(tester, shell, (RequestOptions o) {
          // Solo la primera petición queda en espera: entrar en la lista
          // vuelve a pedirla y esa segunda respuesta ya es normal.
          if (o.uri.path.endsWith('/admin/users') && isFirstRequest) {
            isFirstRequest = false;
            return pending.future;
          }
          return _okServer()(o);
        }, settle: false);
        expect(find.text(AppStrings.adminUsersLoading), findsOneWidget);
        expect(find.text(AppStrings.adminUsersLoadFailed), findsNothing);
        expect(find.text(AppStrings.adminUsersRetry), findsNothing);
        pending.complete(_json(_usersBody()));
        await tester.pumpAndSettle();
        expect(find.text('Marta'), findsOneWidget);
      });

      testWidgets('un 503 deja error persistente y «Try again» recupera', (
        tester,
      ) async {
        bool failing = true;
        await _pump(
          tester,
          shell,
          (RequestOptions o) => failing && o.uri.path.endsWith('/admin/users')
              ? _json(<String, Object>{'code': 'unavailable'}, 503)
              : _okServer()(o),
        );
        expect(find.text(AppStrings.adminUsersUnavailable), findsOneWidget);
        expect(find.text('Marta'), findsNothing);

        failing = false;
        await tester.tap(find.text(AppStrings.adminUsersRetry));
        await tester.pumpAndSettle();
        // La foto de Marta se pide en el cuadro posterior a la lista.
        await tester.pump(const Duration(milliseconds: 50));
        await tester.pumpAndSettle();
        expect(find.text(AppStrings.adminUsersUnavailable), findsNothing);
        expect(find.text('Marta'), findsOneWidget);
      });

      testWidgets('Users and access del perfil cuenta las cuentas reales', (
        tester,
      ) async {
        await _pump(
          tester,
          shell,
          _okServer(),
          home: Scaffold(
            body: Consumer(
              builder: (context, ref, _) => Text(usersAccessSubtitle(ref)),
            ),
          ),
        );
        expect(find.text('3 accounts'), findsOneWidget);
        expect(find.textContaining('invite'), findsNothing);
      });
    });
  }

  group('la lista se vuelve a pedir al entrar (E1)', () {
    // El subtítulo del perfil mantiene vivo `adminUsersProvider`; la pantalla de
    // inicio de la prueba hace lo mismo y abre la lista con un push.
    String martaRole = 'listener';
    _Handler server() => (RequestOptions o) {
      if (o.uri.path == '/api/v1/admin/users') {
        final Map<String, Object?> body = _usersBody();
        final List<Object?> users = body['users']! as List<Object?>;
        (users[1]! as Map<String, Object?>)['role'] = martaRole;
        return _json(body);
      }
      return _okServer()(o);
    };

    Widget home() => Scaffold(
      body: Consumer(
        builder: (context, ref, _) => Column(
          children: <Widget>[
            Text(usersAccessSubtitle(ref)),
            TextButton(
              onPressed: () => Navigator.of(context).push(
                MaterialPageRoute<void>(
                  builder: (_) => const AdminScreen(section: 'users'),
                ),
              ),
              child: const Text('open-users'),
            ),
          ],
        ),
      ),
    );

    testWidgets('con la respuesta ya cacheada, entrar muestra el rol nuevo', (
      tester,
    ) async {
      martaRole = 'listener';
      await _pump(tester, MeloraShell.mobile, server(), home: home());
      expect(find.text('3 accounts'), findsOneWidget);

      martaRole = 'admin';
      await tester.tap(find.text('open-users'));
      await tester.pumpAndSettle();

      expect(find.text('Marta'), findsOneWidget);
      expect(find.text(AppStrings.roleLabel(Role.admin)), findsOneWidget);
      expect(find.text(AppStrings.roleLabel(Role.listener)), findsNothing);
    });

    testWidgets('al recargar se conservan los datos, sin parpadeo a vacío', (
      tester,
    ) async {
      martaRole = 'listener';
      Completer<ResponseBody>? pending;
      final _Handler inner = server();
      await _pump(
        tester,
        MeloraShell.mobile,
        (RequestOptions o) =>
            o.uri.path == '/api/v1/admin/users' && pending != null
            ? pending.future
            : inner(o),
        home: home(),
      );
      pending = Completer<ResponseBody>();
      await tester.tap(find.text('open-users'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 50));

      expect(find.text('Marta'), findsOneWidget);
      expect(find.text(AppStrings.adminUsersLoading), findsNothing);
      pending.complete(_json(_usersBody()));
      await tester.pumpAndSettle();
    });
  });

  testWidgets('el subtítulo no inventa un número si la carga falla', (
    tester,
  ) async {
    await _pump(
      tester,
      MeloraShell.mobile,
      (_) => _json(<String, Object>{'code': 'unavailable'}, 503),
      home: Scaffold(
        body: Consumer(
          builder: (context, ref, _) => Text(usersAccessSubtitle(ref)),
        ),
      ),
    );
    expect(find.text(AppStrings.adminUsersSubUnknown), findsOneWidget);
  });
}
