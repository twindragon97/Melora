/// Modelos de usuario, rol y permisos. Dart puro: prohibido importar
/// Flutter en `domain/`.
library;

/// Rol asignado a un usuario. Es **solo una etiqueta para pintar**: ni la
/// interfaz ni el servidor deciden nada comparando contra `Role` (ADR-0006
/// §1). Lo que decide es [Permission].
enum Role {
  owner('owner'),
  admin('admin'),
  listener('listener');

  const Role(this.wireValue);

  /// El valor que usa la API. Se fija aquí para que renombrar un miembro de
  /// Dart no cambie en silencio lo que se compara con el servidor.
  final String wireValue;

  static Role? fromWire(String value) {
    for (final Role role in Role.values) {
      if (role.wireValue == value) {
        return role;
      }
    }
    return null;
  }
}

/// El catálogo de permisos de ADR-0006 §1, **congelado por el contrato de
/// API**: estos 25 identificadores son los que llegan en `permissions[]` de
/// `GET /api/v1/me/bootstrap`, y renombrar uno cuesta una mayor de API.
///
/// Hasta M4 el cliente tenía su propio catálogo de doce permisos inventados
/// en M0 (`usersInvite`, `serverSettingsWrite`, `ownerOnly`...), ninguno de
/// los cuales existe en el ADR. Servía mientras los permisos se los
/// inventaba la propia app; en cuanto llegan del servidor, un nombre que no
/// coincide es un permiso que nunca se cumple, y en la interfaz eso se ve
/// como una función que desaparece sin motivo.
enum Permission {
  // Biblioteca y reproducción
  libraryRead('library.read'),
  libraryManageOwn('library.manage.own'),
  playlistsManageOwn('playlists.manage.own'),
  playbackUse('playback.use'),
  profileManageOwn('profile.manage.own'),

  // Descargas
  downloadsRequest('downloads.request'),
  downloadsManageOwn('downloads.manage.own'),
  downloadsQueueRead('downloads.queue.read'),
  downloadsQueueManage('downloads.queue.manage'),
  downloadsSettingsManage('downloads.settings.manage'),

  // Catálogo y medios
  catalogCorrect('catalog.correct'),
  mediaDelete('media.delete'),

  // Usuarios
  usersRead('users.read'),
  usersManage('users.manage'),
  usersDelete('users.delete'),
  usersRolesAssign('users.roles.assign'),
  usersRolesAssignAdmin('users.roles.assign.admin'),

  // Invitaciones
  invitationsManage('invitations.manage'),

  // Servidor
  serverSettingsRead('server.settings.read'),
  serverSettingsManage('server.settings.manage'),
  serverStatusRead('server.status.read'),
  providersCredentialsManage('providers.credentials.manage'),
  serverMaintenanceRun('server.maintenance.run'),
  serverRestoreNoticeDismiss('server.restore.notice.dismiss'),
  auditRead('audit.read'),

  // Propietario
  ownerTransfer('owner.transfer');

  const Permission(this.wireValue);

  final String wireValue;

  /// El permiso con ese identificador, o `null` si no se reconoce.
  ///
  /// Devolver `null` en vez de lanzar lo exige ADR-0011 §1: un servidor más
  /// nuevo puede anunciar permisos que esta versión de la app no conoce, y
  /// romperse al verlos convertiría cada función añadida en el servidor en
  /// una actualización obligatoria del cliente.
  static Permission? fromWire(String value) {
    for (final Permission permission in Permission.values) {
      if (permission.wireValue == value) {
        return permission;
      }
    }
    return null;
  }

  /// Traduce la lista que llega en `permissions[]`, ignorando lo desconocido.
  static Set<Permission> setFromWire(Iterable<Object?> values) {
    final Set<Permission> permissions = <Permission>{};
    for (final Object? value in values) {
      if (value is! String) {
        continue;
      }
      final Permission? permission = Permission.fromWire(value);
      if (permission != null) {
        permissions.add(permission);
      }
    }
    return permissions;
  }
}

/// Un usuario de la instancia de Melora.
class User {
  const User({
    required this.id,
    required this.username,
    required this.displayName,
    required this.email,
    required this.role,
    required this.permissions,
    required this.avatarArtworkId,
    required this.memberSince,
    required this.trackCount,
    this.avatarVersion,
  });

  final String id;
  final String username;
  final String displayName;
  final String email;
  final Role role;
  final Set<Permission> permissions;
  final String? avatarArtworkId;
  final DateTime memberSince;

  /// Contador **del usuario**, nunca el de la instancia (`D-03`).
  final int trackCount;

  /// Versión de la foto de perfil del servidor; `null` si no hay foto. Sirve
  /// para invalidar la imagen cacheada cuando cambia.
  final String? avatarVersion;

  User copyWith({
    String? id,
    String? username,
    String? displayName,
    String? email,
    Role? role,
    Set<Permission>? permissions,
    String? avatarArtworkId,
    DateTime? memberSince,
    int? trackCount,
    String? avatarVersion,
    bool clearAvatarVersion = false,
  }) {
    return User(
      id: id ?? this.id,
      username: username ?? this.username,
      displayName: displayName ?? this.displayName,
      email: email ?? this.email,
      role: role ?? this.role,
      permissions: permissions ?? this.permissions,
      avatarArtworkId: avatarArtworkId ?? this.avatarArtworkId,
      memberSince: memberSince ?? this.memberSince,
      trackCount: trackCount ?? this.trackCount,
      avatarVersion: clearAvatarVersion
          ? null
          : (avatarVersion ?? this.avatarVersion),
    );
  }

  @override
  bool operator ==(Object other) {
    if (identical(this, other)) {
      return true;
    }
    return other is User &&
        other.id == id &&
        other.username == username &&
        other.displayName == displayName &&
        other.email == email &&
        other.role == role &&
        _setEquals(other.permissions, permissions) &&
        other.avatarArtworkId == avatarArtworkId &&
        other.memberSince == memberSince &&
        other.trackCount == trackCount &&
        other.avatarVersion == avatarVersion;
  }

  @override
  int get hashCode => Object.hash(
    id,
    username,
    displayName,
    email,
    role,
    Object.hashAllUnordered(permissions),
    avatarArtworkId,
    memberSince,
    trackCount,
    avatarVersion,
  );

  @override
  String toString() => 'User(id: $id, username: $username, role: $role)';
}

bool _setEquals<T>(Set<T> a, Set<T> b) {
  if (a.length != b.length) {
    return false;
  }
  return a.containsAll(b);
}
