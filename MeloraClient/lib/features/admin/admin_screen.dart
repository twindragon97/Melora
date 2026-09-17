/// Administración dentro de MeloraClient (`m0-client-architecture.md` §9.1
/// #26, bloque B7c).
///
/// `D-05`: **no hay panel web aparte**. Toda la administración vive aquí, en
/// móvil y en escritorio, y se muestra según los permisos efectivos que
/// devuelve el servidor. Ocultarla en el cliente **no es una medida de
/// seguridad**: MeloraServer valida el permiso en cada petición.
///
/// `D-24`: las reglas de quién puede tocar a quién las aplica
/// `AdminController`, que devuelve un resultado en vez de aplicar el cambio
/// cuando la operación no está permitida. Esta pantalla solo las refleja.
///
/// `D-29`: de los proveedores se muestran **estados**, nunca el secreto. Ni
/// siquiera enmascarado: el modelo de dominio no tiene campo para él.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/theme/app_spacing.dart';
import '../../app/theme/melora_shell.dart';
import '../../domain/admin.dart';
import '../../domain/download.dart';
import '../../domain/user.dart';
import '../../mock/mock_clock.dart';
import '../../state/admin_controller.dart';
import '../../state/catalog_controller.dart';
import '../../state/session_controller.dart';
import '../../state/toast_controller.dart';
import '../../ui/restricted_state.dart';
import '../../ui/settings_group.dart';
import '../../ui/strings/app_strings.dart';

class AdminScreen extends ConsumerWidget {
  const AdminScreen({required this.section, super.key});

  final String section;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final SessionState session = ref.watch(sessionControllerProvider);
    final bool canAdminister =
        session.permissions.contains(Permission.usersRead) ||
        session.permissions.contains(Permission.serverSettingsRead) ||
        session.permissions.contains(Permission.downloadsManage);

    if (!canAdminister) {
      // El texto explica que faltan permisos **sin revelar** qué contiene la
      // sección restringida.
      return Scaffold(
        appBar: AppBar(title: const Text(AppStrings.navAdmin)),
        body: const SafeArea(
          child: Center(child: RestrictedState(shell: MeloraShell.mobile)),
        ),
      );
    }

    return Scaffold(
      appBar: AppBar(title: Text(_titleFor(section))),
      body: SafeArea(
        child: Padding(
          padding: const EdgeInsets.all(AppSpacing.lg),
          child: switch (section) {
            'users' => const _UsersSection(),
            'invitations' => const _InvitationsSection(),
            'queue' => const _QueueSection(),
            'storage' => const _StorageSection(),
            'providers' => const _ProvidersSection(),
            _ => const _AdminIndex(),
          },
        ),
      ),
    );
  }

  String _titleFor(String section) => switch (section) {
    'users' => AppStrings.adminUsers,
    'invitations' => AppStrings.adminInvitations,
    'queue' => AppStrings.adminDownloadQueueGlobal,
    'storage' => AppStrings.adminStorage,
    'providers' => AppStrings.adminProviders,
    _ => AppStrings.navAdmin,
  };
}

class _AdminIndex extends StatelessWidget {
  const _AdminIndex();

  @override
  Widget build(BuildContext context) {
    return const SettingsGroup(
      shell: MeloraShell.mobile,
      rows: <SettingsRow>[
        SettingsRow.label(label: AppStrings.adminIndexHint),
      ],
    );
  }
}

class _UsersSection extends ConsumerWidget {
  const _UsersSection();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final AdminState admin = ref.watch(adminControllerProvider);
    final AdminController controller = ref.read(
      adminControllerProvider.notifier,
    );
    final SessionState session = ref.watch(sessionControllerProvider);
    final String actingUserId = session.user?.id ?? '';

    return ListView(
      children: <Widget>[
        SettingsGroup(
          shell: MeloraShell.mobile,
          rows: <SettingsRow>[
            for (final ManagedUser managed in admin.managedUsers)
              SettingsRow.navigable(
                label: managed.user.displayName,
                subtitle: managed.isDisabled
                    ? AppStrings.adminUserDisabled
                    : managed.user.role.name,
                onTap: () {
                  // Desactivar es **reversible** y es una operación distinta
                  // de eliminar (`D-24`).
                  final AdminActionResult result = managed.isDisabled
                      ? controller.enableUser(
                          actingUserId: actingUserId,
                          targetUserId: managed.user.id,
                        )
                      : controller.disableUser(
                          actingUserId: actingUserId,
                          targetUserId: managed.user.id,
                        );
                  ref
                      .read(toastControllerProvider.notifier)
                      .show(_messageFor(result));
                },
              ),
          ],
        ),
      ],
    );
  }

  /// Cuando la operación no está permitida, el usuario ve **por qué**, no un
  /// silencio ni un cambio que no ocurrió.
  String _messageFor(AdminActionResult result) => switch (result) {
    AdminActionResult.applied => AppStrings.adminActionApplied,
    AdminActionResult.forbidden => AppStrings.adminActionForbidden,
    AdminActionResult.wouldLeaveInstanceWithoutOwner =>
      AppStrings.adminActionNeedsOwner,
    AdminActionResult.notFound => AppStrings.adminActionNotFound,
  };
}

class _InvitationsSection extends ConsumerWidget {
  const _InvitationsSection();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final AdminState admin = ref.watch(adminControllerProvider);

    return ListView(
      children: <Widget>[
        SettingsGroup(
          shell: MeloraShell.mobile,
          rows: <SettingsRow>[
            for (final Invitation invitation in admin.invitations)
              SettingsRow.value(
                label: invitation.inviteeEmail ?? invitation.code,
                value: _stateFor(invitation),
              ),
          ],
        ),
      ],
    );
  }

  String _stateFor(Invitation invitation) {
    if (invitation.isRevoked) {
      return AppStrings.adminInvitationRevoked;
    }
    if (invitation.isUsed) {
      return AppStrings.adminInvitationUsed;
    }
    // Contra el reloj del mock, no contra `DateTime.now()`: M0 exige que la
    // pantalla sea determinista y que "caducada" signifique siempre lo mismo.
    if (invitation.expiresAt.isBefore(MockClock.now)) {
      return AppStrings.adminInvitationExpired;
    }
    return AppStrings.adminInvitationValid;
  }
}

/// Cola global con **atribución** (`D-45`): un administrador con permiso ve
/// quién pidió cada descarga. Un usuario normal nunca ve esto.
class _QueueSection extends ConsumerWidget {
  const _QueueSection();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final AdminState admin = ref.watch(adminControllerProvider);
    final CatalogController catalog = ref.read(
      catalogControllerProvider.notifier,
    );

    return ListView(
      children: <Widget>[
        SettingsGroup(
          shell: MeloraShell.mobile,
          rows: <SettingsRow>[
            for (final DownloadRequest request in admin.globalDownloadQueue)
              SettingsRow.value(
                label: catalog.trackById(request.trackId)?.title ??
                    request.trackId,
                value: request.requestedByUserId,
              ),
          ],
        ),
      ],
    );
  }
}

/// Estadísticas de **instancia** (`D-03`). Aquí sí tiene sentido el "12,480
/// tracks · 186 albums" del prototipo; dentro de "Your library" no.
class _StorageSection extends ConsumerWidget {
  const _StorageSection();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final StorageStats stats = ref.watch(adminControllerProvider).storage;

    return SettingsGroup(
      shell: MeloraShell.mobile,
      rows: <SettingsRow>[
        SettingsRow.value(
          label: AppStrings.adminStorageTracks,
          value: '${stats.trackCount}',
        ),
        SettingsRow.value(
          label: AppStrings.adminStorageAlbums,
          value: '${stats.albumCount}',
        ),
        SettingsRow.value(
          label: AppStrings.adminStorageAudio,
          value: AppStrings.adminStorageBytes(stats.audioBytes),
        ),
        SettingsRow.value(
          label: AppStrings.adminStorageArtwork,
          value: AppStrings.adminStorageBytes(stats.artworkBytes),
        ),
      ],
    );
  }
}

/// `D-29`: solo estados. El secreto no se enseña, no se enmascara y no se
/// devuelve al cliente después de guardarse.
class _ProvidersSection extends ConsumerWidget {
  const _ProvidersSection();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final AdminState admin = ref.watch(adminControllerProvider);

    return SettingsGroup(
      shell: MeloraShell.mobile,
      rows: <SettingsRow>[
        for (final ProviderStatus provider in admin.providers)
          SettingsRow.value(
            label: provider.name,
            value: _stateFor(provider.state),
          ),
      ],
    );
  }

  String _stateFor(ProviderConfigState state) => switch (state) {
    ProviderConfigState.configured => AppStrings.adminProviderConfigured,
    ProviderConfigState.notConfigured => AppStrings.adminProviderNotConfigured,
    ProviderConfigState.needsUpdate => AppStrings.adminProviderNeedsUpdate,
    ProviderConfigState.authError => AppStrings.adminProviderAuthError,
  };
}
