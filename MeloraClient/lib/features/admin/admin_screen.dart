/// Administración dentro de MeloraClient, con la anatomía de las subvistas de
/// administración del prototipo móvil (M:L1269-1330).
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
///
/// Del prototipo se quitan "Library and scanning" (`D-16`: no hay escaneo de
/// carpetas locales en v1) y las copias de seguridad, que no tienen decisión
/// ni contrato todavía.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/theme/app_colors.dart';
import '../../app/theme/app_gradients.dart';
import '../../app/theme/melora_shell.dart';
import '../../domain/admin.dart';
import '../../domain/download.dart';
import '../../domain/track.dart';
import '../../domain/user.dart';
import '../../mock/mock_clock.dart';
import '../../state/admin_controller.dart';
import '../../state/catalog_controller.dart';
import '../../state/session_controller.dart';
import '../../state/toast_controller.dart';
import '../../ui/restricted_state.dart';
import '../../ui/settings_group.dart';
import '../../ui/strings/app_strings.dart';
import '../common/page_header.dart';
import '../common/page_layout.dart';
import '../profile/profile_screen.dart' show canAdministerInstance, isLiveJob;
import '../profile/sub_page.dart';

/// Degradados de los avatares de usuario, en el orden del prototipo.
const List<String> _avatarGradients = <String>['mix', 'puppets', 'zep', 'gnr'];

class AdminScreen extends ConsumerWidget {
  const AdminScreen({required this.section, super.key});

  final String section;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final SessionState session = ref.watch(sessionControllerProvider);

    if (!canAdministerInstance(session.permissions)) {
      // El texto explica que faltan permisos **sin revelar** qué contiene la
      // sección restringida.
      return const Scaffold(
        backgroundColor: AppColors.app,
        body: SafeArea(
          child: Padding(
            padding: EdgeInsets.fromLTRB(
              pageSideGap,
              pageTopGap,
              pageSideGap,
              0,
            ),
            child: Column(
              children: <Widget>[
                PageHeader(title: AppStrings.navAdmin, small: true),
                Expanded(
                  child: Center(
                    child: RestrictedState(shell: MeloraShell.mobile),
                  ),
                ),
              ],
            ),
          ),
        ),
      );
    }

    return switch (section) {
      'queue' => const _QueueView(),
      'storage' => const _StorageView(),
      'providers' => const _SourcesView(),
      // Las invitaciones viven dentro de "Users and access", como en el
      // prototipo.
      _ => const _UsersView(),
    };
  }
}

String _initialsOf(String name) =>
    name.length < 2 ? name.toUpperCase() : name.substring(0, 2).toUpperCase();

/// Iniciales de una invitación: las del email o, sin email, las del código
/// sin su prefijo común ("INVITE-ANA-B7K2" → "AN").
String _invitationInitials(Invitation invitation) {
  final String source =
      invitation.inviteeEmail ??
      invitation.code.replaceFirst(RegExp(r'^INVITE-'), '');
  return _initialsOf(source);
}

class _UsersView extends ConsumerWidget {
  const _UsersView();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final AdminState admin = ref.watch(adminControllerProvider);
    final AdminController controller = ref.read(
      adminControllerProvider.notifier,
    );
    final SessionState session = ref.watch(sessionControllerProvider);
    final String actingUserId = session.user?.id ?? '';
    final List<Invitation> pending = admin.invitations
        .where((Invitation i) => i.isPendingAt(MockClock.now))
        .toList();

    void show(String message) =>
        ref.read(toastControllerProvider.notifier).show(message);

    return SubPage(
      title: AppStrings.adminUsersTitle,
      lead: AppStrings.adminUsersLead,
      isAdmin: true,
      children: <Widget>[
        SubPageStats(
          stats: <SubPageStat>[
            SubPageStat(
              label: AppStrings.adminAccounts,
              value: '${admin.managedUsers.length}',
            ),
            SubPageStat(
              label: AppStrings.adminInvited,
              value: '${pending.length}',
              color: AppColors.warningLight,
            ),
          ],
        ),
        SettingsGroup(
          shell: MeloraShell.mobile,
          rows: <SettingsRow>[
            for (int i = 0; i < admin.managedUsers.length; i++)
              _userRow(
                admin.managedUsers[i],
                i,
                onTap: () {
                  final ManagedUser managed = admin.managedUsers[i];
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
                  show(_messageFor(result));
                },
              ),
          ],
        ),
        if (admin.invitations.isNotEmpty)
          SettingsGroup(
            shell: MeloraShell.mobile,
            title: AppStrings.adminInvitations,
            rows: <SettingsRow>[
              for (final Invitation invitation in admin.invitations)
                SettingsRow.label(
                  label: invitation.inviteeEmail ?? invitation.code,
                  subtitle: AppStrings.roleLabel(invitation.role),
                  leadingInitials: _invitationInitials(invitation),
                  leadingGradient: AppGradients.cover('gnr'),
                  tag: _invitationState(invitation),
                  tagColor: _invitationColor(invitation),
                ),
            ],
          ),
        if (session.permissions.contains(Permission.invitationsManage))
          SubPageAction(
            label: AppStrings.adminUsersInvite,
            onPressed: () {
              controller.createInvitation(role: Role.listener);
              show(AppStrings.adminInviteCreated);
            },
          ),
      ],
    );
  }

  SettingsRow _userRow(
    ManagedUser managed,
    int index, {
    required VoidCallback onTap,
  }) {
    final User user = managed.user;
    return SettingsRow.label(
      label: user.displayName,
      subtitle: user.email,
      leadingInitials: _initialsOf(user.displayName),
      leadingGradient: AppGradients.cover(
        _avatarGradients[index % _avatarGradients.length],
      ),
      tag: managed.isDisabled
          ? AppStrings.adminUserDisabled
          : AppStrings.roleLabel(user.role),
      tagColor: managed.isDisabled
          ? AppColors.errorLight
          : switch (user.role) {
              Role.owner => AppColors.warningLight,
              Role.admin => AppColors.violetLight,
              Role.listener => AppColors.textMuted,
            },
      onTap: onTap,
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

  String _invitationState(Invitation invitation) {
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

  Color _invitationColor(Invitation invitation) {
    if (invitation.isRevoked || invitation.expiresAt.isBefore(MockClock.now)) {
      return AppColors.textMuted;
    }
    return invitation.isUsed ? AppColors.success : AppColors.blueLight;
  }
}

/// Cola global con **atribución** (`D-45`): un administrador con permiso ve
/// cuántos trabajos tiene cada cuenta. Un usuario normal nunca ve esto.
class _QueueView extends ConsumerWidget {
  const _QueueView();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final AdminState admin = ref.watch(adminControllerProvider);
    final AdminController controller = ref.read(
      adminControllerProvider.notifier,
    );
    final Map<String, Availability> global = ref
        .watch(catalogControllerProvider)
        .globalAvailability;

    final Map<String, (int, int)> jobsByUser = <String, (int, int)>{};
    int downloading = 0;
    int queued = 0;
    for (final DownloadRequest request in admin.globalDownloadQueue) {
      final Availability? state = global[request.trackId];
      if (!isLiveJob(state)) {
        continue;
      }
      final bool isActive = state != Availability.queued;
      if (isActive) {
        downloading++;
      } else {
        queued++;
      }
      final (int, int) current =
          jobsByUser[request.requestedByUserId] ?? (0, 0);
      jobsByUser[request.requestedByUserId] = isActive
          ? (current.$1 + 1, current.$2)
          : (current.$1, current.$2 + 1);
    }

    final List<ManagedUser> users = admin.managedUsers;
    String nameOf(String userId) {
      for (final ManagedUser managed in users) {
        if (managed.user.id == userId) {
          return managed.user.displayName;
        }
      }
      return userId;
    }

    int indexOf(String userId) {
      final int index = users.indexWhere(
        (ManagedUser managed) => managed.user.id == userId,
      );
      return index < 0 ? 0 : index;
    }

    return SubPage(
      title: AppStrings.adminQueueTitle,
      lead: AppStrings.adminQueueLead,
      isAdmin: true,
      children: <Widget>[
        SubPageStats(
          stats: <SubPageStat>[
            SubPageStat(
              label: AppStrings.availabilityLabel(
                Availability.downloading,
                MeloraShell.mobile,
              ),
              value: '$downloading',
              color: AppColors.blueLight,
            ),
            SubPageStat(
              label: AppStrings.availabilityLabel(
                Availability.queued,
                MeloraShell.mobile,
              ),
              value: '$queued',
              color: AppColors.warningLight,
            ),
          ],
        ),
        SettingsGroup(
          shell: MeloraShell.mobile,
          title: AppStrings.adminJobsByAccount,
          rows: jobsByUser.isEmpty
              ? const <SettingsRow>[
                  SettingsRow.label(
                    label: AppStrings.adminQueueIdle,
                    subtitle: AppStrings.adminQueueIdleSub,
                  ),
                ]
              : <SettingsRow>[
                  for (final MapEntry<String, (int, int)> entry
                      in jobsByUser.entries)
                    SettingsRow.label(
                      label: nameOf(entry.key),
                      subtitle: AppStrings.adminJobCount(
                        entry.value.$1 + entry.value.$2,
                      ),
                      leadingInitials: _initialsOf(nameOf(entry.key)),
                      leadingGradient: AppGradients.cover(
                        _avatarGradients[indexOf(entry.key) %
                            _avatarGradients.length],
                      ),
                      tag: entry.value.$1 > 0
                          ? AppStrings.adminJobActive
                          : AppStrings.adminJobQueued,
                      tagColor: entry.value.$1 > 0
                          ? AppColors.blueLight
                          : AppColors.warningLight,
                    ),
                ],
        ),
        SettingsGroup(
          shell: MeloraShell.mobile,
          title: AppStrings.adminQueueSettings,
          rows: <SettingsRow>[
            SettingsRow.toggle(
              label: AppStrings.adminPauseQueue,
              subtitle: AppStrings.adminPauseQueueSub,
              toggleValue: admin.isGlobalQueuePaused,
              onToggleChanged: (bool pause) => pause
                  ? controller.pauseGlobalQueue()
                  : controller.resumeGlobalQueue(),
            ),
          ],
        ),
      ],
    );
  }
}

/// Estadísticas de **instancia** (`D-03`). Aquí sí tiene sentido el "12,480
/// tracks · 186 albums" del prototipo; dentro de "Your library" no.
class _StorageView extends ConsumerWidget {
  const _StorageView();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final StorageStats stats = ref.watch(adminControllerProvider).storage;
    final int total = stats.totalBytes == 0 ? 1 : stats.totalBytes;

    return SubPage(
      title: AppStrings.adminStorageTitle,
      lead: AppStrings.adminStorageLead,
      isAdmin: true,
      children: <Widget>[
        StorageBar(
          label: AppStrings.adminStorageDisk,
          meta: AppStrings.adminStorageMeta(stats),
          parts: <StorageBarPart>[
            StorageBarPart(
              fraction: stats.audioBytes / total,
              color: AppColors.blue,
              label: AppStrings.adminStoragePart(
                AppStrings.adminStorageAudio,
                stats.audioBytes,
              ),
            ),
            StorageBarPart(
              fraction: stats.artworkBytes / total,
              color: AppColors.violet,
              label: AppStrings.adminStoragePart(
                AppStrings.adminStorageArtwork,
                stats.artworkBytes,
              ),
            ),
          ],
        ),
        SubPageStats(
          stats: <SubPageStat>[
            SubPageStat(
              label: AppStrings.adminStorageTracks,
              value: AppStrings.compactCount(stats.trackCount),
            ),
            SubPageStat(
              label: AppStrings.adminStorageAlbums,
              value: AppStrings.compactCount(stats.albumCount),
              color: AppColors.blueLight,
            ),
          ],
        ),
      ],
    );
  }
}

/// `D-29`: solo estados. El secreto no se enseña, no se enmascara y no se
/// devuelve al cliente después de guardarse.
class _SourcesView extends ConsumerWidget {
  const _SourcesView();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final AdminState admin = ref.watch(adminControllerProvider);

    return SubPage(
      title: AppStrings.adminSourcesTitle,
      lead: AppStrings.adminSourcesLead,
      isAdmin: true,
      children: <Widget>[
        SettingsGroup(
          shell: MeloraShell.mobile,
          rows: <SettingsRow>[
            for (int i = 0; i < admin.providers.length; i++)
              SettingsRow.label(
                label: admin.providers[i].name,
                leadingInitials: _initialsOf(admin.providers[i].name),
                leadingGradient: AppGradients.cover(
                  const <String>['zep', 'night', 'thunder'][i % 3],
                ),
                tag: AppStrings.adminProviderStateLabel(
                  admin.providers[i].state,
                ),
                tagColor: switch (admin.providers[i].state) {
                  ProviderConfigState.configured => AppColors.success,
                  ProviderConfigState.notConfigured => AppColors.textMuted,
                  ProviderConfigState.needsUpdate => AppColors.warningLight,
                  ProviderConfigState.authError => AppColors.errorLight,
                },
              ),
          ],
        ),
      ],
    );
  }
}
