/// Paquetes de permisos **de mentira**, solo para los datos de demostración.
///
/// Los permisos efectivos **deben venir del servidor**: se resuelven allí y
/// llegan en `permissions[]` de `GET /api/v1/me/bootstrap`. Por eso este mapa
/// ya no vive en el dominio.
///
/// Sobrevive aquí, y solo aquí, porque los **usuarios simulados** de la
/// pantalla de administración (`mock_admin.dart`) todavía necesitan tener
/// permisos para pintarse. Cuando esa pantalla deje de depender de ellos,
/// este fichero desaparece.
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

/// Los mismos paquetes que resuelve el servidor, copiados para los datos simulados.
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
