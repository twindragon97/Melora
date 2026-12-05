// El catálogo de permisos del cliente tiene que ser, literalmente, el del
// servidor. Sustituye a `role_permissions_test.dart`, que comprobaba el mapa
// rol -> permisos del dominio: ese mapa desapareció en M5 porque los permisos
// efectivos los resuelve el servidor y llegan en `permissions[]` de
// `/me/bootstrap` (ADR-0006 §1, criterio 4 de D-77).
//
// Lo que se vigila ahora es distinto y más importante: **que los
// identificadores coincidan**. Un nombre que no coincide no da error en
// ninguna parte -- simplemente es un permiso que nunca se cumple --, y en la
// pantalla eso se ve como una función que desapareció sin motivo.

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/domain/user.dart';

/// Los 25 identificadores de ADR-0006 §1, escritos **a mano**.
///
/// Derivarlos del propio enum haría que la prueba aprobara cualquier cambio
/// que alguien hiciera en él, que es justo lo que no puede pasar sin que
/// nadie se entere: estos nombres viajan por la red y renombrar uno cuesta
/// una mayor de API. La misma lista está escrita, también a mano, en
/// `MeloraServer/tests/unit/test_permissions.py`: si las dos copias dejan de
/// coincidir, una de las dos pruebas se pone roja.
const Set<String> _catalogoCongelado = <String>{
  'library.read',
  'library.manage.own',
  'playlists.manage.own',
  'playback.use',
  'profile.manage.own',
  'downloads.request',
  'downloads.manage.own',
  'downloads.queue.read',
  'downloads.queue.manage',
  'downloads.settings.manage',
  'catalog.correct',
  'media.delete',
  'users.read',
  'users.manage',
  'users.delete',
  'users.roles.assign',
  'users.roles.assign.admin',
  'invitations.manage',
  'server.settings.read',
  'server.settings.manage',
  'server.status.read',
  'providers.credentials.manage',
  'server.maintenance.run',
  'server.restore.notice.dismiss',
  'audit.read',
  'owner.transfer',
};

void main() {
  test('el catálogo del cliente es exactamente el del servidor', () {
    expect(
      Permission.values.map((Permission p) => p.wireValue).toSet(),
      _catalogoCongelado,
    );
    expect(_catalogoCongelado, hasLength(26));
  });

  test('los roles usan los mismos valores que la base de datos', () {
    expect(
      Role.values.map((Role r) => r.wireValue).toSet(),
      <String>{'owner', 'admin', 'listener'},
    );
  });

  group('traducción de lo que llega por la red', () {
    test('un identificador conocido se reconoce', () {
      expect(Permission.fromWire('users.read'), Permission.usersRead);
      expect(Role.fromWire('listener'), Role.listener);
    });

    test('un identificador desconocido no revienta: se ignora', () {
      // ADR-0011 §1. Un servidor más nuevo puede anunciar permisos que esta
      // versión de la app no conoce, y romperse al verlos convertiría cada
      // función añadida en el servidor en una actualización obligatoria del
      // cliente.
      expect(Permission.fromWire('permiso.del.futuro'), isNull);
      expect(Role.fromWire('superadmin'), isNull);
    });

    test('una lista mezclada conserva lo conocido y descarta el resto', () {
      final Set<Permission> permisos = Permission.setFromWire(<Object?>[
        'library.read',
        'permiso.del.futuro',
        'playback.use',
        42,
        null,
      ]);

      expect(permisos, <Permission>{
        Permission.libraryRead,
        Permission.playbackUse,
      });
    });

    test('una lista vacía es un usuario sin permisos, no un error', () {
      // Y **no** se rellena con nada: que el conjunto vacío signifique
      // "vacío" es lo que M5 vino a arreglar. Hasta M4, ocho pantallas lo
      // interpretaban como "finge que es un Listener".
      expect(Permission.setFromWire(<Object?>[]), isEmpty);
    });
  });
}
