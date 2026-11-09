// M24a-2 P1: carreras entre llamadas solapadas del controlador de sesión
// (relecturas de permisos, `verifyThenEnd`, `isSigningOut`) y datos de
// administración tras cerrar sesión. Controlador, interceptor y repositorio
// reales; el servidor es el del arnés de sesión.

import 'dart:convert';

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/admin_users_repository.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/state/admin_audit.dart';
import 'package:melora_client/state/admin_downloads_queue.dart';
import 'package:melora_client/state/admin_users.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/session_harness.dart';

Future<void> _settle() async {
  for (int i = 0; i < 30; i++) {
    await Future<void>.delayed(Duration.zero);
  }
}

ResponseBody _bootstrap(
  String role,
  List<String> permissions,
  int permissionsVersion,
) => jsonBody(<String, dynamic>{
  'user': <String, dynamic>{
    'id': 'user-ana',
    'username': 'ana',
    'display_name': 'ana',
    'email': 'ana@example.test',
    'role': role,
    'created_at': '2026-01-01T00:00:00Z',
  },
  'permissions': permissions,
  'permissions_version': permissionsVersion,
  'server_features': <String>[],
});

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

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late SessionHarness harness;

  setUp(() => harness = SessionHarness());
  tearDown(() => harness.dispose());

  Future<void> signIn(String user) async {
    await harness.signIn(user);
    await _settle();
    expect(harness.state.phase, ConnectionPhase.authenticated);
  }

  test('una relectura vieja que llega la última no pisa la nueva', () async {
    await signIn('ana');
    final HeldRequest older = harness.holdPath('/me/bootstrap');
    final HeldRequest newer = harness.holdPath('/me/bootstrap');

    final Future<void> first = harness.controller.reloadPermissions();
    await older.entered;
    final Future<void> second = harness.controller.reloadPermissions();
    await newer.entered;

    // La nueva (versión 3, sin permiso de descarga) llega antes que la vieja
    // (versión 2, con él).
    newer.release(_bootstrap('listener', <String>[], 3));
    await second;
    older.release(_bootstrap('admin', <String>['users.read'], 2));
    await first;
    await _settle();

    expect(harness.state.permissions, isEmpty);
    expect(harness.state.user!.role, Role.listener);
  });

  test('una relectura con la misma versión sí se aplica', () async {
    await signIn('ana');
    harness.onRequest = (RequestOptions options) =>
        options.uri.path.endsWith('/me/bootstrap')
        ? _bootstrap('admin', <String>['users.read'], 5)
        : null;
    await harness.controller.reloadPermissions();
    harness.onRequest = (RequestOptions options) =>
        options.uri.path.endsWith('/me/bootstrap')
        ? _bootstrap('listener', <String>[], 5)
        : null;
    await harness.controller.reloadPermissions();

    expect(harness.state.permissions, isEmpty);
  });

  test('el bootstrap del login siembra la versión: una relectura más vieja '
      'no se aplica', () async {
    harness.onRequest = (RequestOptions options) =>
        options.uri.path.endsWith('/me/bootstrap')
        ? _bootstrap('listener', <String>[], 5)
        : null;
    await signIn('ana');
    harness.onRequest = (RequestOptions options) =>
        options.uri.path.endsWith('/me/bootstrap')
        ? _bootstrap('admin', <String>['users.read'], 4)
        : null;
    await harness.controller.reloadPermissions();

    expect(harness.state.permissions, isEmpty);
    expect(harness.state.user!.role, Role.listener);
  });

  test('la versión aplicada no sobrevive a otra sesión', () async {
    await signIn('ana');
    harness.onRequest = (RequestOptions options) =>
        options.uri.path.endsWith('/me/bootstrap')
        ? _bootstrap('listener', <String>[], 9)
        : null;
    await harness.controller.reloadPermissions();

    // El bootstrap de la sesión nueva es el del servidor por defecto
    // (versión 1); con el de arriba aún puesto sembraría la versión 9.
    harness.onRequest = null;
    await signIn('ana');
    harness.onRequest = (RequestOptions options) =>
        options.uri.path.endsWith('/me/bootstrap')
        ? _bootstrap('admin', <String>['users.read'], 1)
        : null;
    await harness.controller.reloadPermissions();

    expect(harness.state.permissions, contains(Permission.usersRead));
  });

  test(
    'dos verifyThenEnd solapados: el texto de la última sobrevive a la primera',
    () async {
      await signIn('ana');
      final HeldRequest first = harness.holdPath('/me/bootstrap');
      final HeldRequest second = harness.holdPath('/me/bootstrap');

      final Future<void> a = harness.controller.verifyThenEnd('texto A');
      await first.entered;
      final Future<void> b = harness.controller.verifyThenEnd(
        AppStrings.loginAccountDisabled,
      );
      await second.entered;

      // La primera termina bien y su `finally` no debe borrar el texto de la
      // segunda, que acaba cerrando la sesión.
      first.release(_bootstrap('listener', <String>[], 1));
      await a;
      second.release(_problem401('auth.session_revoked'));
      await b;
      await _settle();

      expect(harness.state.phase, ConnectionPhase.authRequired);
      expect(harness.state.errorMessage, AppStrings.loginAccountDisabled);
    },
  );

  test(
    'isSigningOut es falso en la sesión nueva aunque siga un revoke-all viejo',
    () async {
      await signIn('ana');
      final HeldRequest revoke = harness.holdPath('/me/sessions/revoke');
      final Future<bool> revoking = harness.controller.revokeAllSessions();
      await revoke.entered;
      expect(harness.controller.isSigningOut, isTrue);

      await signIn('bob');
      expect(harness.controller.isSigningOut, isFalse);

      revoke.release();
      await revoking;
    },
  );

  test(
    'cerrar sesión invalida el registro y el detalle de administración',
    () async {
      await signIn('ana');
      harness.container.listen(adminAuditProvider, (_, _) {});
      harness.container.listen(adminUserDetailProvider('u1'), (_, _) {});
      await _settle();
      final AdminAuditState auditBefore = harness.container.read(
        adminAuditProvider,
      );
      final AsyncValue<AdminUserDetailResult> detailBefore = harness.container
          .read(adminUserDetailProvider('u1'));
      expect(auditBefore.isLoading, isFalse);

      await harness.controller.signOut();
      await _settle();

      // El detalle ya se reconstruye solo al cambiar la sesión (la escucha); el
      // registro la lee sin escucharla, así que sólo la invalidación lo vacía.
      expect(
        identical(harness.container.read(adminAuditProvider), auditBefore),
        isFalse,
      );
      expect(
        identical(
          harness.container.read(adminUserDetailProvider('u1')),
          detailBefore,
        ),
        isFalse,
      );
    },
  );

  test(
    'cerrar sesión invalida la cola de descargas de administración',
    () async {
      await signIn('ana');
      int notifications = 0;
      harness.container.listen(adminDownloadsQueueProvider, (_, _) {
        notifications++;
      });
      await _settle();
      final int beforeSignOut = notifications;

      await harness.controller.signOut();
      await _settle();

      // Si sólo la invalidación la reconstruye, hay al menos un aviso nuevo
      // (cargando); sin ella el valor de quien salió se queda.
      expect(notifications, greaterThan(beforeSignOut));
    },
  );
}
