/// Paquetes de permisos **de mentira**, solo para los datos de demostración.
///
/// Hasta M4, este mapa vivía en `domain/user.dart` con el nombre
/// `rolePermissions` y era lo que decidía de verdad qué veía el usuario en la
/// app. Eso es exactamente lo que ADR-0006 §1 (criterio 4 de D-77) dice que
/// **debe venir del servidor**: los permisos efectivos se resuelven allí y
/// llegan en `permissions[]` de `GET /api/v1/me/bootstrap`. M5 lo retiró del
/// dominio.
///
/// Sobrevive aquí, y solo aquí, porque los **usuarios simulados** de la
/// pantalla de administración (`mock_admin.dart`) todavía necesitan tener
/// permisos para pintarse, y esa pantalla no habla con el servidor hasta
/// M24a. En cuanto lo haga, este fichero desaparece con ella.
///
/// No lo importe nada fuera de `lib/mock/` ni de `admin_controller.dart`: un
/// permiso de mentira usado en un camino real es un permiso que nadie
/// comprueba.
library;

import '../domain/user.dart';

const Set<Permission> _listener = <Permission>{
  Permission.libraryRead,
  Permission.libraryManageOwn,
  Permission.playlistsManageOwn,
  Permission.playbackUse,
  Permission.profileManageOwn,
  Permission.downloadsRequest,
  Permission.downloadsManageOwn,
};

const Set<Permission> _admin = <Permission>{
  ..._listener,
  Permission.usersRead,
  Permission.usersManage,
  Permission.usersDelete,
  Permission.usersRolesAssign,
  Permission.invitationsManage,
  Permission.downloadsQueueRead,
  Permission.downloadsQueueManage,
  Permission.downloadsSettingsManage,
  Permission.serverSettingsRead,
  Permission.serverSettingsManage,
  Permission.serverStatusRead,
  Permission.providersCredentialsManage,
  Permission.serverMaintenanceRun,
  Permission.auditRead,
  Permission.catalogCorrect,
  Permission.mediaDelete,
};

const Set<Permission> _owner = <Permission>{
  ..._admin,
  Permission.usersRolesAssignAdmin,
  Permission.ownerTransfer,
};

/// Los mismos paquetes que ADR-0006 §1, copiados para los datos simulados.
///
/// Que sean una copia es aceptable **porque no autorizan nada**: si se
/// desincronizan del servidor, lo único que pasa es que un usuario de mentira
/// de la pantalla de administración se pinta con permisos de mentira
/// distintos. El día que esa pantalla lea usuarios reales, esta copia se va.
const Map<Role, Set<Permission>> mockRolePermissions = <Role, Set<Permission>>{
  Role.owner: _owner,
  Role.admin: _admin,
  Role.listener: _listener,
};
