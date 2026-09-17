/// Modelos de usuario, rol y permisos. Dart puro: prohibido importar
/// Flutter en `domain/`.
library;

/// Rol asignado a un usuario. Es solo una etiqueta administrativa: la UI
/// nunca compara contra `Role`, siempre consulta [Permission] a través de
/// `User.permissions.contains(...)`.
enum Role { owner, admin, listener }

/// Los doce permisos de `m0-client-architecture.md` §5. Cada capacidad de
/// la app se protege con uno de estos, nunca con una comparación de rol.
enum Permission {
  usersRead,
  usersInvite,
  usersDisable,
  downloadsManage,
  downloadsRequest,
  serverSettingsRead,
  serverSettingsWrite,
  ownerOnly,
  libraryRead,
  playlistManageOwn,
  playbackUse,
  profileManageOwn,
}

/// Permisos propios de cualquier usuario autenticado, sin capacidades
/// administrativas.
const Set<Permission> _listenerPermissions = <Permission>{
  Permission.downloadsRequest,
  Permission.libraryRead,
  Permission.playlistManageOwn,
  Permission.playbackUse,
  Permission.profileManageOwn,
};

/// Permisos de administración, sin las capacidades exclusivas del Owner.
const Set<Permission> _adminPermissions = <Permission>{
  ..._listenerPermissions,
  Permission.usersRead,
  Permission.usersInvite,
  Permission.usersDisable,
  Permission.downloadsManage,
  Permission.serverSettingsRead,
  Permission.serverSettingsWrite,
};

/// Todos los permisos, incluido `ownerOnly`.
const Set<Permission> _ownerPermissions = <Permission>{
  ..._adminPermissions,
  Permission.ownerOnly,
};

/// El rol es un conjunto de permisos, no una jerarquía implícita: este mapa
/// es la única fuente de verdad de qué permisos trae cada rol.
const Map<Role, Set<Permission>> rolePermissions = <Role, Set<Permission>>{
  Role.owner: _ownerPermissions,
  Role.admin: _adminPermissions,
  Role.listener: _listenerPermissions,
};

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
        other.trackCount == trackCount;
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
