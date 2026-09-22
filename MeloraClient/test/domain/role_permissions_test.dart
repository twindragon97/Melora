// Pruebas de `rolePermissions` (bloque B1): el rol es un conjunto de
// permisos, no una comparación de cadenas.

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/domain/user.dart';

void main() {
  group('rolePermissions', () {
    test(
      'listener no tiene usersRead, downloadsManage ni serverSettingsWrite',
      () {
        final Set<Permission> listenerPermissions =
            rolePermissions[Role.listener]!;

        expect(listenerPermissions.contains(Permission.usersRead), isFalse);
        expect(
          listenerPermissions.contains(Permission.downloadsManage),
          isFalse,
        );
        expect(
          listenerPermissions.contains(Permission.serverSettingsWrite),
          isFalse,
        );
      },
    );

    test('admin no tiene ownerOnly', () {
      final Set<Permission> adminPermissions = rolePermissions[Role.admin]!;

      expect(adminPermissions.contains(Permission.ownerOnly), isFalse);
    });

    test('admin sí tiene las capacidades administrativas', () {
      final Set<Permission> adminPermissions = rolePermissions[Role.admin]!;

      expect(adminPermissions.contains(Permission.usersRead), isTrue);
      expect(adminPermissions.contains(Permission.downloadsManage), isTrue);
      expect(adminPermissions.contains(Permission.serverSettingsWrite), isTrue);
    });

    test('owner tiene los doce permisos', () {
      final Set<Permission> ownerPermissions = rolePermissions[Role.owner]!;

      expect(ownerPermissions.length, Permission.values.length);
      expect(ownerPermissions.containsAll(Permission.values), isTrue);
    });

    test('todos los roles comparten el núcleo de permisos de usuario', () {
      for (final Role role in Role.values) {
        final Set<Permission> permissions = rolePermissions[role]!;

        expect(permissions.contains(Permission.libraryRead), isTrue);
        expect(permissions.contains(Permission.playlistManageOwn), isTrue);
        expect(permissions.contains(Permission.playbackUse), isTrue);
        expect(permissions.contains(Permission.profileManageOwn), isTrue);
        expect(permissions.contains(Permission.downloadsRequest), isTrue);
      }
    });
  });
}
