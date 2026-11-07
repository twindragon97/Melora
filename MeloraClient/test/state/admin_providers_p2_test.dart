// M24a-2 arreglo cliente P2: relecturas por cambios ajenos a la URL, cota fija
// de «Last 7 days» entre páginas, id codificado en la ruta y ninguna petición
// de lista sin `users.read`.
library;

import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/admin_users_repository.dart';
import 'package:melora_client/data/api/auth_repository.dart'
    show sessionDioProvider;
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/features/profile/profile_screen.dart';
import 'package:melora_client/state/admin_audit.dart';
import 'package:melora_client/state/admin_users.dart';
import 'package:melora_client/state/session_controller.dart';

class _Adapter implements HttpClientAdapter {
  final List<Uri> uris = <Uri>[];

  @override
  void close({bool force = false}) {}

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    uris.add(options.uri);
    final Object body = switch (options.uri.path) {
      '/api/v1/admin/audit' => <String, Object?>{
        'items': <Object?>[],
        'next_cursor': options.uri.queryParameters['cursor'] == null
            ? 'c2'
            : null,
      },
      '/api/v1/admin/users' => <String, Object?>{'users': <Object?>[]},
      _ => <String, Object?>{},
    };
    return ResponseBody.fromString(
      jsonEncode(body),
      200,
      headers: <String, List<String>>{
        Headers.contentTypeHeader: <String>['application/json'],
      },
    );
  }
}

class _Session extends SessionController {
  _Session(this.initialPermissions);

  final Set<Permission> initialPermissions;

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
    permissions: initialPermissions,
    rememberDevice: false,
    activeSessions: const [],
  );

  /// Cambia algo que no es la URL, como hace un refresco de permisos.
  void touch() {
    state = state.copyWith(permissions: <Permission>{Permission.usersRead});
  }
}

ProviderContainer _container(_Adapter adapter, Set<Permission> permissions) {
  final ProviderContainer container = ProviderContainer(
    overrides: [
      sessionControllerProvider.overrideWith(() => _Session(permissions)),
      sessionDioProvider.overrideWithValue(Dio()..httpClientAdapter = adapter),
    ],
  );
  addTearDown(container.dispose);
  return container;
}

int _count(_Adapter adapter, String path) =>
    adapter.uris.where((Uri u) => u.path == path).length;

void main() {
  test('lista y detalle no se relanzan por un cambio ajeno a la URL', () async {
    final _Adapter adapter = _Adapter();
    final ProviderContainer container = _container(adapter, <Permission>{});
    container.listen(adminUsersProvider, (_, _) {});
    container.listen(adminUserDetailProvider('u1'), (_, _) {});
    await container.read(adminUsersProvider.future);
    await container.read(adminUserDetailProvider('u1').future);

    (container.read(sessionControllerProvider.notifier) as _Session).touch();
    await Future<void>.delayed(Duration.zero);
    await container.read(adminUsersProvider.future);

    expect(_count(adapter, '/api/v1/admin/users'), 1);
    expect(_count(adapter, '/api/v1/admin/users/u1'), 1);
  });

  test('la página 2 de «Last 7 days» usa el mismo occurred_from', () async {
    final _Adapter adapter = _Adapter();
    final ProviderContainer container = _container(adapter, <Permission>{});
    container.listen(adminAuditProvider, (_, _) {});
    final AdminAuditController controller = container.read(
      adminAuditProvider.notifier,
    );
    // Deja pasar la carga inicial de «All» que programa build().
    await Future<void>.delayed(const Duration(milliseconds: 20));
    await controller.select(AuditFilter.lastSevenDays);
    // Pasa el reloj lo suficiente para que una cota recalculada difiera.
    await Future<void>.delayed(const Duration(milliseconds: 20));
    await controller.loadMore();

    final List<Uri> pages = adapter.uris
        .where((Uri u) => u.path == '/api/v1/admin/audit')
        .toList();
    final String? first =
        pages[pages.length - 2].queryParameters['occurred_from'];
    final String? second = pages.last.queryParameters['occurred_from'];
    expect(pages.last.queryParameters['cursor'], 'c2');
    expect(first, isNotNull);
    expect(second, first);
  });

  test('un id con / o ? se codifica en la ruta', () async {
    final _Adapter adapter = _Adapter();
    final AdminUsersRepository repository = AdminUsersRepository(
      Dio()..httpClientAdapter = adapter,
    );
    const String id = 'a/b?c';
    await repository.fetchUser(baseUrl: 'http://melora.test', userId: id);
    await repository.disable(baseUrl: 'http://melora.test', userId: id);
    await repository.fetchAvatar(baseUrl: 'http://melora.test', userId: id);

    expect(adapter.uris.map((Uri u) => u.path), <String>[
      '/api/v1/admin/users/a%2Fb%3Fc',
      '/api/v1/admin/users/a%2Fb%3Fc/disable',
      '/api/v1/users/a%2Fb%3Fc/avatar',
    ]);
    expect(adapter.uris.every((Uri u) => !u.hasQuery), isTrue);
  });

  testWidgets('sin users.read el subtítulo no pide la lista', (tester) async {
    final _Adapter adapter = _Adapter();
    final ProviderContainer container = _container(adapter, <Permission>{});
    String? subtitle;
    await tester.pumpWidget(
      UncontrolledProviderScope(
        container: container,
        child: MaterialApp(
          home: Consumer(
            builder: (context, ref, _) {
              subtitle = usersAccessSubtitle(ref);
              return const SizedBox();
            },
          ),
        ),
      ),
    );
    await tester.pump();

    expect(subtitle, isNotNull);
    expect(_count(adapter, '/api/v1/admin/users'), 0);
  });
}
