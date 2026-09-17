// Pruebas de `AdminController` (bloque B3b, `D-24`): un Admin no puede
// tocar a otro Admin ni al Owner; solo el Owner concede el rol Admin;
// `transferOwnership` deja exactamente un Owner; desactivar es reversible
// y distinto de eliminar.

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/domain/admin.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/state/admin_controller.dart';

const String joelId = 'user-joel'; // Owner en el mock.
const String martaId = 'user-marta'; // Admin en el mock.
const String luisId = 'user-luis'; // Listener (desactivado) en el mock.

void main() {
  late ProviderContainer container;

  setUp(() {
    container = ProviderContainer();
    addTearDown(container.dispose);
  });

  AdminController controller() =>
      container.read(adminControllerProvider.notifier);

  AdminState state() => container.read(adminControllerProvider);

  ManagedUser userById(String id) =>
      state().managedUsers.firstWhere((ManagedUser m) => m.user.id == id);

  test('un Admin no puede desactivar a otro Admin', () {
    controller().changeRole(
      actingUserId: joelId,
      targetUserId: luisId,
      newRole: Role.admin,
    );
    // Baseline conocida: el mock trae a luis ya desactivado, así que se
    // reactiva primero para poder comprobar que el intento de marta no
    // cambia nada.
    controller().enableUser(actingUserId: joelId, targetUserId: luisId);

    final AdminActionResult result = controller().disableUser(
      actingUserId: martaId,
      targetUserId: luisId,
    );

    expect(result, AdminActionResult.forbidden);
    expect(userById(luisId).isDisabled, isFalse);
  });

  test('un Admin no puede eliminar a otro Admin', () {
    controller().changeRole(
      actingUserId: joelId,
      targetUserId: luisId,
      newRole: Role.admin,
    );

    final AdminActionResult result = controller().deleteUser(
      actingUserId: martaId,
      targetUserId: luisId,
    );

    expect(result, AdminActionResult.forbidden);
    expect(
      state().managedUsers.any((ManagedUser m) => m.user.id == luisId),
      isTrue,
    );
  });

  test('un Admin no puede tocar al Owner', () {
    final AdminActionResult disable = controller().disableUser(
      actingUserId: martaId,
      targetUserId: joelId,
    );
    final AdminActionResult delete = controller().deleteUser(
      actingUserId: martaId,
      targetUserId: joelId,
    );
    final AdminActionResult changeRole = controller().changeRole(
      actingUserId: martaId,
      targetUserId: joelId,
      newRole: Role.admin,
    );

    expect(disable, AdminActionResult.wouldLeaveInstanceWithoutOwner);
    expect(delete, AdminActionResult.wouldLeaveInstanceWithoutOwner);
    expect(changeRole, AdminActionResult.wouldLeaveInstanceWithoutOwner);
    expect(userById(joelId).user.role, Role.owner);
  });

  test('solo el Owner concede el rol Admin', () {
    final AdminActionResult byAdmin = controller().changeRole(
      actingUserId: martaId,
      targetUserId: luisId,
      newRole: Role.admin,
    );
    expect(byAdmin, AdminActionResult.forbidden);
    expect(userById(luisId).user.role, Role.listener);

    final AdminActionResult byOwner = controller().changeRole(
      actingUserId: joelId,
      targetUserId: luisId,
      newRole: Role.admin,
    );
    expect(byOwner, AdminActionResult.applied);
    expect(userById(luisId).user.role, Role.admin);
  });

  test('changeRole no puede asignar directamente el rol Owner', () {
    final AdminActionResult result = controller().changeRole(
      actingUserId: joelId,
      targetUserId: martaId,
      newRole: Role.owner,
    );

    expect(result, AdminActionResult.forbidden);
    expect(userById(joelId).user.role, Role.owner);
    expect(userById(martaId).user.role, Role.admin);
  });

  test('transferOwnership deja exactamente un Owner activo', () {
    final AdminActionResult result = controller().transferOwnership(
      actingUserId: joelId,
      targetUserId: martaId,
    );

    expect(result, AdminActionResult.applied);
    expect(userById(martaId).user.role, Role.owner);
    expect(userById(joelId).user.role, Role.admin);

    final int ownerCount = state().managedUsers
        .where((ManagedUser m) => m.user.role == Role.owner)
        .length;
    expect(ownerCount, 1);
  });

  test('solo el Owner puede transferir la propiedad', () {
    final AdminActionResult result = controller().transferOwnership(
      actingUserId: martaId,
      targetUserId: luisId,
    );

    expect(result, AdminActionResult.forbidden);
    expect(userById(joelId).user.role, Role.owner);
  });

  test('desactivar es reversible y distinto de eliminar', () {
    expect(userById(luisId).isDisabled, isTrue);

    final AdminActionResult enabled = controller().enableUser(
      actingUserId: joelId,
      targetUserId: luisId,
    );
    expect(enabled, AdminActionResult.applied);
    expect(userById(luisId).isDisabled, isFalse);

    final AdminActionResult disabledAgain = controller().disableUser(
      actingUserId: joelId,
      targetUserId: luisId,
    );
    expect(disabledAgain, AdminActionResult.applied);
    expect(userById(luisId).isDisabled, isTrue);
    // Desactivado, pero sigue existiendo: no es lo mismo que eliminar.
    expect(
      state().managedUsers.any((ManagedUser m) => m.user.id == luisId),
      isTrue,
    );

    final AdminActionResult deleted = controller().deleteUser(
      actingUserId: joelId,
      targetUserId: luisId,
    );
    expect(deleted, AdminActionResult.applied);
    expect(
      state().managedUsers.any((ManagedUser m) => m.user.id == luisId),
      isFalse,
    );
  });

  test('actuar sobre un usuario inexistente da notFound', () {
    final AdminActionResult result = controller().disableUser(
      actingUserId: joelId,
      targetUserId: 'user-does-not-exist',
    );

    expect(result, AdminActionResult.notFound);
  });

  test('createInvitation añade una invitación y revokeInvitation la marca', () {
    final Invitation created = controller().createInvitation(
      role: Role.listener,
      inviteeEmail: 'new-listener@melora.io',
    );

    expect(
      state().invitations.any((Invitation i) => i.id == created.id),
      isTrue,
    );

    controller().revokeInvitation(created.id);
    final Invitation revoked = state().invitations.firstWhere(
      (Invitation i) => i.id == created.id,
    );
    expect(revoked.isRevoked, isTrue);
  });

  test('pausar y reanudar la cola global', () {
    expect(state().isGlobalQueuePaused, isFalse);
    controller().pauseGlobalQueue();
    expect(state().isGlobalQueuePaused, isTrue);
    controller().resumeGlobalQueue();
    expect(state().isGlobalQueuePaused, isFalse);
  });

  test('cancelGlobalRequest quita la solicitud de la cola global', () {
    final String firstRequestId = state().globalDownloadQueue.first.id;
    controller().cancelGlobalRequest(firstRequestId);

    expect(
      state().globalDownloadQueue.any(
        (request) => request.id == firstRequestId,
      ),
      isFalse,
    );
  });
}
