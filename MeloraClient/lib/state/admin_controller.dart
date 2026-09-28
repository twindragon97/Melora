/// Controlador de Administración: usuarios gestionados, invitaciones, cola
/// global de descargas, almacenamiento y proveedores
/// (`m0-client-architecture.md` §6, bloque B3b).
///
/// Las comprobaciones de `D-24` que hace este controlador son **UX, no
/// seguridad** (`D-05`): evitan que la UI de M0 ofrezca una acción que un
/// backend real rechazaría, pero el servidor siempre vuelve a validar cada
/// petición por su cuenta. Nada de lo que hay aquí sustituye esa
/// validación.
///
/// Riverpod 3: `Notifier` + `NotifierProvider`, `Ref` no genérico.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../domain/admin.dart';
import '../domain/download.dart';
import '../domain/user.dart';
import '../mock/mock_permissions.dart';
import '../mock/mock_admin.dart' as mock_admin;
import '../mock/mock_clock.dart';

/// Resultado de una acción administrativa mutante.
enum AdminActionResult {
  /// El cambio se aplicó.
  applied,

  /// El actor no tiene permiso para actuar sobre este objetivo concreto
  /// (`D-24`: un Admin no puede tocar a otro Admin ni al Owner; solo el
  /// Owner concede o retira el rol Admin).
  forbidden,

  /// La acción dejaría la instancia sin un Owner activo, o con más de uno.
  /// La única vía correcta para cambiar quién es el Owner es
  /// [AdminController.transferOwnership], que mueve el rol en una sola
  /// operación.
  wouldLeaveInstanceWithoutOwner,

  /// El usuario objetivo (o el actor) no existe en `managedUsers`.
  notFound,
}

/// Estado inmutable de Administración.
class AdminState {
  const AdminState({
    required this.managedUsers,
    required this.invitations,
    required this.globalDownloadQueue,
    required this.isGlobalQueuePaused,
    required this.storage,
    required this.providers,
  });

  final List<ManagedUser> managedUsers;
  final List<Invitation> invitations;
  final List<DownloadRequest> globalDownloadQueue;
  final bool isGlobalQueuePaused;
  final StorageStats storage;
  final List<ProviderStatus> providers;

  AdminState copyWith({
    List<ManagedUser>? managedUsers,
    List<Invitation>? invitations,
    List<DownloadRequest>? globalDownloadQueue,
    bool? isGlobalQueuePaused,
    StorageStats? storage,
    List<ProviderStatus>? providers,
  }) {
    return AdminState(
      managedUsers: managedUsers ?? this.managedUsers,
      invitations: invitations ?? this.invitations,
      globalDownloadQueue: globalDownloadQueue ?? this.globalDownloadQueue,
      isGlobalQueuePaused: isGlobalQueuePaused ?? this.isGlobalQueuePaused,
      storage: storage ?? this.storage,
      providers: providers ?? this.providers,
    );
  }

  @override
  bool operator ==(Object other) {
    if (identical(this, other)) {
      return true;
    }
    return other is AdminState &&
        _listEquals(other.managedUsers, managedUsers) &&
        _listEquals(other.invitations, invitations) &&
        _listEquals(other.globalDownloadQueue, globalDownloadQueue) &&
        other.isGlobalQueuePaused == isGlobalQueuePaused &&
        other.storage == storage &&
        _listEquals(other.providers, providers);
  }

  @override
  int get hashCode => Object.hash(
    Object.hashAll(managedUsers),
    Object.hashAll(invitations),
    Object.hashAll(globalDownloadQueue),
    isGlobalQueuePaused,
    storage,
    Object.hashAll(providers),
  );

  @override
  String toString() =>
      'AdminState(managedUsers: ${managedUsers.length}, '
      'invitations: ${invitations.length})';
}

class AdminController extends Notifier<AdminState> {
  /// Contador de invitaciones creadas en esta sesión, para dar ids y
  /// códigos únicos sin depender de `DateTime.now()` (prohibido para
  /// mantener M0 determinista).
  int _nextInvitationSeq = 1;

  @override
  AdminState build() {
    return AdminState(
      managedUsers: List<ManagedUser>.of(mock_admin.managedUsers),
      invitations: List<Invitation>.of(mock_admin.invitations),
      globalDownloadQueue: List<DownloadRequest>.of(
        mock_admin.globalDownloadQueue,
      ),
      isGlobalQueuePaused: false,
      storage: mock_admin.instanceStorageStats,
      providers: List<ProviderStatus>.of(mock_admin.providerStatuses),
    );
  }

  ManagedUser? _findUser(String userId) {
    for (final ManagedUser managed in state.managedUsers) {
      if (managed.user.id == userId) {
        return managed;
      }
    }
    return null;
  }

  /// Reglas comunes de `D-24` para mutaciones sobre `target`: nunca al
  /// Owner (usar [transferOwnership]), y a otro Admin solo si quien actúa
  /// es el Owner.
  AdminActionResult? _guardMutation(ManagedUser acting, ManagedUser target) {
    if (target.user.role == Role.owner) {
      return AdminActionResult.wouldLeaveInstanceWithoutOwner;
    }
    if (target.user.role == Role.admin && acting.user.role != Role.owner) {
      return AdminActionResult.forbidden;
    }
    return null;
  }

  void _replaceUser(ManagedUser updated) {
    state = state.copyWith(
      managedUsers: <ManagedUser>[
        for (final ManagedUser managed in state.managedUsers)
          managed.user.id == updated.user.id ? updated : managed,
      ],
    );
  }

  /// Reversible: el usuario deja de poder entrar, pero sigue existiendo.
  AdminActionResult disableUser({
    required String actingUserId,
    required String targetUserId,
  }) {
    final ManagedUser? acting = _findUser(actingUserId);
    final ManagedUser? target = _findUser(targetUserId);
    if (acting == null || target == null) {
      return AdminActionResult.notFound;
    }
    final AdminActionResult? blocked = _guardMutation(acting, target);
    if (blocked != null) {
      return blocked;
    }
    _replaceUser(target.copyWith(isDisabled: true));
    return AdminActionResult.applied;
  }

  /// Reversa de [disableUser].
  AdminActionResult enableUser({
    required String actingUserId,
    required String targetUserId,
  }) {
    final ManagedUser? acting = _findUser(actingUserId);
    final ManagedUser? target = _findUser(targetUserId);
    if (acting == null || target == null) {
      return AdminActionResult.notFound;
    }
    final AdminActionResult? blocked = _guardMutation(acting, target);
    if (blocked != null) {
      return blocked;
    }
    _replaceUser(target.copyWith(isDisabled: false));
    return AdminActionResult.applied;
  }

  /// Destructivo y distinto de desactivar: el usuario deja de existir en
  /// `managedUsers`.
  AdminActionResult deleteUser({
    required String actingUserId,
    required String targetUserId,
  }) {
    final ManagedUser? acting = _findUser(actingUserId);
    final ManagedUser? target = _findUser(targetUserId);
    if (acting == null || target == null) {
      return AdminActionResult.notFound;
    }
    final AdminActionResult? blocked = _guardMutation(acting, target);
    if (blocked != null) {
      return blocked;
    }
    state = state.copyWith(
      managedUsers: state.managedUsers
          .where((ManagedUser managed) => managed.user.id != targetUserId)
          .toList(),
    );
    return AdminActionResult.applied;
  }

  AdminActionResult changeRole({
    required String actingUserId,
    required String targetUserId,
    required Role newRole,
  }) {
    final ManagedUser? acting = _findUser(actingUserId);
    final ManagedUser? target = _findUser(targetUserId);
    if (acting == null || target == null) {
      return AdminActionResult.notFound;
    }
    if (newRole == Role.owner) {
      // Conceder Owner por esta vía dejaría dos Owners a la vez.
      // `transferOwnership` es el único camino que mueve el rol de forma
      // atómica.
      return AdminActionResult.forbidden;
    }
    final AdminActionResult? blocked = _guardMutation(acting, target);
    if (blocked != null) {
      return blocked;
    }
    if (newRole == Role.admin && acting.user.role != Role.owner) {
      // `_guardMutation` mira el rol ACTUAL de `target`, no el que se le
      // quiere asignar: esto cubre "solo el Owner concede el rol Admin"
      // cuando el objetivo todavía no era Admin.
      return AdminActionResult.forbidden;
    }
    _replaceUser(
      target.copyWith(
        user: target.user.copyWith(
          role: newRole,
          permissions: mockRolePermissions[newRole]!,
        ),
      ),
    );
    return AdminActionResult.applied;
  }

  /// Mueve el rol Owner de `actingUserId` a `targetUserId` en una sola
  /// operación: el antiguo Owner pasa a Admin en el mismo cambio de
  /// estado, así que nunca hay un instante con cero o dos Owners.
  AdminActionResult transferOwnership({
    required String actingUserId,
    required String targetUserId,
  }) {
    final ManagedUser? acting = _findUser(actingUserId);
    final ManagedUser? target = _findUser(targetUserId);
    if (acting == null || target == null) {
      return AdminActionResult.notFound;
    }
    if (acting.user.role != Role.owner) {
      return AdminActionResult.forbidden;
    }
    if (acting.user.id == target.user.id) {
      // Transferir a sí mismo no tiene sentido y no lo pide ninguna
      // pantalla de M0.
      return AdminActionResult.forbidden;
    }

    final ManagedUser newOwner = target.copyWith(
      user: target.user.copyWith(
        role: Role.owner,
        permissions: mockRolePermissions[Role.owner]!,
      ),
    );
    final ManagedUser formerOwner = acting.copyWith(
      user: acting.user.copyWith(
        role: Role.admin,
        permissions: mockRolePermissions[Role.admin]!,
      ),
    );

    state = state.copyWith(
      managedUsers: <ManagedUser>[
        for (final ManagedUser managed in state.managedUsers)
          if (managed.user.id == newOwner.user.id)
            newOwner
          else if (managed.user.id == formerOwner.user.id)
            formerOwner
          else
            managed,
      ],
    );
    return AdminActionResult.applied;
  }

  /// Crea una invitación. La UI ya oculta este control a quien no tenga
  /// `Permission.invitationsManage`; este controlador no repite esa comprobación
  /// porque no forma parte de las reglas de `D-24` sobre modificar a otros
  /// usuarios.
  Invitation createInvitation({required Role role, String? inviteeEmail}) {
    final int seq = _nextInvitationSeq++;
    final Invitation invitation = Invitation(
      id: 'invite-created-$seq',
      code: 'INVITE-CREATED-$seq',
      role: role,
      createdAt: MockClock.now,
      expiresAt: MockClock.daysFromNow(7),
      isRevoked: false,
      isUsed: false,
      inviteeEmail: inviteeEmail,
    );
    state = state.copyWith(
      invitations: <Invitation>[...state.invitations, invitation],
    );
    return invitation;
  }

  void revokeInvitation(String invitationId) {
    state = state.copyWith(
      invitations: <Invitation>[
        for (final Invitation invitation in state.invitations)
          invitation.id == invitationId
              ? invitation.copyWith(isRevoked: true)
              : invitation,
      ],
    );
  }

  void pauseGlobalQueue() {
    state = state.copyWith(isGlobalQueuePaused: true);
  }

  void resumeGlobalQueue() {
    state = state.copyWith(isGlobalQueuePaused: false);
  }

  void cancelGlobalRequest(String requestId) {
    state = state.copyWith(
      globalDownloadQueue: state.globalDownloadQueue
          .where((DownloadRequest request) => request.id != requestId)
          .toList(),
    );
  }
}

final NotifierProvider<AdminController, AdminState> adminControllerProvider =
    NotifierProvider<AdminController, AdminState>(AdminController.new);

bool _listEquals<T>(List<T> a, List<T> b) {
  if (a.length != b.length) {
    return false;
  }
  for (int i = 0; i < a.length; i++) {
    if (a[i] != b[i]) {
      return false;
    }
  }
  return true;
}
