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

import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'package:go_router/go_router.dart';

import '../../app/layout_resolver.dart';
import '../../app/routing/routes.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_gradients.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../data/api/admin_invitations_repository.dart';
import '../../data/api/admin_users_repository.dart';
import '../../domain/admin.dart';
import '../../domain/download.dart';
import '../../domain/track.dart';
import '../../domain/user.dart';
import '../../state/admin_controller.dart';
import '../../state/admin_users.dart';
import '../../state/catalog_controller.dart';
import '../../state/session_controller.dart';
import '../../ui/restricted_state.dart';
import '../../ui/settings_group.dart';
import '../../ui/strings/app_strings.dart';
import '../common/page_header.dart';
import '../common/page_layout.dart';
import '../profile/profile_screen.dart' show canAdministerInstance, isLiveJob;
import '../profile/sub_page.dart';
import 'admin_audit_view.dart';
import 'admin_invitation_detail.dart';
import 'admin_invite_create.dart';
import 'admin_user_detail.dart';

/// Ancho del panel de detalle de escritorio (D05).
/// `.panel` del prototipo: 420 px con 22 de relleno, fondo propio y filete a
/// la izquierda.
const double _detailPanelWidth = 420;
const double _detailPanelPadding = 22;
const Color _detailPanelColor = AppColors.desktopChrome;

const List<String> _avatarGradients = adminAvatarGradients;

class AdminScreen extends ConsumerWidget {
  const AdminScreen({required this.section, super.key});

  final String section;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final SessionState session = ref.watch(sessionControllerProvider);

    // El registro tiene su propio permiso (`audit.read`); el resto, cualquiera
    // de los administrativos.
    final bool isAllowed = section == 'audit'
        ? session.permissions.contains(Permission.auditRead)
        : canAdministerInstance(session.permissions);
    if (!isAllowed) {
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
      'audit' => const AdminAuditView(),
      // Las invitaciones viven dentro de "Users and access", como en el
      // prototipo.
      _ => const _UsersView(),
    };
  }
}

String _initialsOf(String name) =>
    name.length < 2 ? name.toUpperCase() : name.substring(0, 2).toUpperCase();

/// Cuentas reales (`GET /admin/users`), en el orden del servidor. La sección
/// «Pending invites» del prototipo llega con M24a-3 y no se pinta aquí. Tocar
/// una fila abre el detalle: ruta propia en móvil (05) y panel junto a la
/// tabla en escritorio (D05).
class _UsersView extends ConsumerStatefulWidget {
  const _UsersView();

  @override
  ConsumerState<_UsersView> createState() => _UsersViewState();
}

class _UsersViewState extends ConsumerState<_UsersView> {
  String? _selectedUserId;

  /// La invitación abierta en el panel de escritorio. Se guarda entera y no su
  /// id: tras un `404` la lista ya no la trae y el panel debe seguir con su
  /// aviso. Elegir una cuenta o una invitación suelta la otra selección.
  PendingInvitation? _selectedInvitation;

  @override
  void initState() {
    super.initState();
    // Mismo motivo que arriba, para las invitaciones pendientes.
    final bool invitesWereAlive = ref.exists(adminInvitationsProvider);
    if (invitesWereAlive) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) {
          ref.invalidate(adminInvitationsProvider);
        }
      });
    }
    // El subtítulo «N accounts» del perfil mantiene vivo el proveedor, así que
    // sin esto la lista reutilizaría una respuesta vieja (rol desfasado).
    // Invalidar conserva el valor anterior mientras recarga: sin parpadeo.
    // Solo si ya estaba vivo: en frío el `watch` de `build` ya lo pide, e
    // invalidar lanzaría una segunda petición idéntica.
    final bool wasAlive = ref.exists(adminUsersProvider);
    if (wasAlive) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) {
          ref.invalidate(adminUsersProvider);
        }
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final AsyncValue<AdminUsersResult> async = ref.watch(adminUsersProvider);
    final AdminUsersResult? result = async.value;
    final bool isDesktop =
        ref.watch(meloraShellProvider) == MeloraShell.desktop;
    // Sin `invitations.manage` la petición daría 403: ni se hace.
    final bool canManageInvitations = ref.watch(
      sessionControllerProvider.select(
        (s) => s.permissions.contains(Permission.invitationsManage),
      ),
    );
    final AsyncValue<PendingInvitationsResult>? invitationsAsync =
        canManageInvitations ? ref.watch(adminInvitationsProvider) : null;
    final PendingInvitationsResult? invitationsResult =
        invitationsAsync?.value;
    final List<PendingInvitation>? invitations =
        invitationsResult is PendingInvitationsLoaded
        ? invitationsResult.invitations
        : null;
    // Un fallo de las invitaciones no tapa la lista de cuentas: se dice aparte.
    final Widget? invitationsError =
        invitationsAsync != null &&
            invitations == null &&
            (invitationsResult != null || invitationsAsync.hasError)
        ? _UsersError(
            message: invitationsResult is PendingInvitationsForbidden
                ? AppStrings.adminInviteForbidden
                : AppStrings.adminInviteLoadFailed,
            onRetry: invitationsResult is PendingInvitationsForbidden
                ? null
                : () => ref.invalidate(adminInvitationsProvider),
          )
        : null;

    final List<Widget> body = switch (result) {
      null => <Widget>[
        async.hasError
            ? _UsersError(
                message: AppStrings.adminUsersLoadFailed,
                onRetry: () => ref.invalidate(adminUsersProvider),
              )
            : const _UsersLoading(),
      ],
      AdminUsersLoaded(:final List<AdminUserSummary> users) => <Widget>[
        SubPageStats(
          stats: <SubPageStat>[
            SubPageStat(
              label: AppStrings.adminAccounts,
              value: '${users.length}',
            ),
            if (invitations != null)
              SubPageStat(
                label: AppStrings.adminPendingInvites,
                value: '${invitations.length}',
                color: AppColors.warningLight,
              ),
          ],
        ),
        isDesktop
            ? Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: <Widget>[
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.stretch,
                      children: <Widget>[
                        _UsersTable(
                          users: users,
                          avatars: _avatarsOf(ref, users),
                          selectedUserId: _selectedUserId,
                          onSelect: (String id) => setState(() {
                            _selectedUserId = id;
                            _selectedInvitation = null;
                          }),
                        ),
                        if (invitations != null && invitations.isNotEmpty) ...<Widget>[
                          const SizedBox(height: 22),
                          _InvitationsTable(
                            invitations: invitations,
                            selectedId: _selectedInvitation?.id,
                            onSelect: (PendingInvitation invitation) =>
                                setState(() {
                                  _selectedInvitation = invitation;
                                  _selectedUserId = null;
                                }),
                          ),
                        ],
                        if (invitationsError != null) ...<Widget>[
                          const SizedBox(height: 22),
                          invitationsError,
                        ],
                      ],
                    ),
                  ),
                  if (_selectedUserId != null ||
                      _selectedInvitation != null) ...<Widget>[
                    const SizedBox(width: 24),
                    Container(
                      key: const ValueKey<String>('admin-detail-panel'),
                      width: _detailPanelWidth,
                      padding: const EdgeInsets.all(_detailPanelPadding),
                      decoration: const BoxDecoration(
                        color: _detailPanelColor,
                        border: Border(
                          left: BorderSide(color: AppColors.rowDivider),
                        ),
                      ),
                      child: _selectedInvitation != null
                          ? AdminInvitationDetailPanel(
                              key: ValueKey<String>(_selectedInvitation!.id),
                              invitation: _selectedInvitation!,
                              onRevoked: () =>
                                  setState(() => _selectedInvitation = null),
                            )
                          : AdminUserDetailPanel(
                              key: ValueKey<String>(_selectedUserId!),
                              userId: _selectedUserId!,
                              onDeleted: () =>
                                  setState(() => _selectedUserId = null),
                            ),
                    ),
                  ],
                ],
              )
            : Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: <Widget>[
                  SettingsGroup(
                    shell: MeloraShell.mobile,
                    title: AppStrings.adminAccounts,
                    rows: <SettingsRow>[
                      for (int i = 0; i < users.length; i++)
                        _userRow(users[i], _avatarsOf(ref, users)[i]),
                    ],
                  ),
                  if (invitations != null && invitations.isNotEmpty)
                    Padding(
                      padding: const EdgeInsets.only(top: 20),
                      child: SettingsGroup(
                        shell: MeloraShell.mobile,
                        title: AppStrings.adminPendingInvites,
                        rows: <SettingsRow>[
                          for (final PendingInvitation invitation in invitations)
                            _invitationRow(invitation),
                        ],
                      ),
                    ),
                  if (invitationsError != null)
                    Padding(
                      padding: const EdgeInsets.only(top: 20),
                      child: invitationsError,
                    ),
                ],
              ),
      ],
      AdminUsersForbidden() => <Widget>[
        const _UsersError(message: AppStrings.adminUsersForbidden),
      ],
      AdminUsersUnavailable() => <Widget>[
        _UsersError(
          message: AppStrings.adminUsersUnavailable,
          onRetry: () => ref.invalidate(adminUsersProvider),
        ),
      ],
      AdminUsersFailure() => <Widget>[
        _UsersError(
          message: AppStrings.adminUsersLoadFailed,
          onRetry: () => ref.invalidate(adminUsersProvider),
        ),
      ],
    };

    return SubPage(
      title: AppStrings.adminUsersTitle,
      lead: AppStrings.adminUsersLead,
      isAdmin: true,
      desktopHeaderAction: canManageInvitations && isDesktop
          ? const InviteLauncherButton()
          : null,
      children: <Widget>[
        ...body,
        if (canManageInvitations && !isDesktop) const InviteLauncherButton(),
      ],
    );
  }

  /// Foto de cada cuenta, en el orden de [users]; `null` si no tiene o aún
  /// no ha llegado (mientras tanto se ve la inicial).
  static List<Uint8List?> _avatarsOf(
    WidgetRef ref,
    List<AdminUserSummary> users,
  ) => <Uint8List?>[
    for (final AdminUserSummary user in users)
      user.avatarVersion == null
          ? null
          : ref
                .watch(
                  otherUserAvatarBytesProvider((
                    userId: user.userId,
                    version: user.avatarVersion!,
                  )),
                )
                .value,
  ];

  SettingsRow _userRow(AdminUserSummary user, Uint8List? photo) {
    return SettingsRow.label(
      onTap: () => context.push(Routes.adminUser(user.userId)),
      label: _nameOf(user),
      subtitle: _subtitleOf(user),
      leadingInitials: _initialsOf(user.displayName),
      leadingGradient: adminAvatarGradient(user.userId),
      leadingImageBytes: photo,
      tag: _tagOf(user),
      tagColor: _tagColorOf(user),
    );
  }

  SettingsRow _invitationRow(PendingInvitation invitation) {
    return SettingsRow.label(
      onTap: () => context.push(Routes.adminInvitation(invitation.id)),
      label: invitationTitle(invitation.role),
      subtitle: _invitationSubtitle(invitation),
      leadingInitials: '✉',
      tag: invitationRoleLabel(invitation.role),
      tagColor: invitationRoleColor(invitation.role),
    );
  }
}

/// «Created by marta · expires in 23 h».
String _invitationSubtitle(PendingInvitation invitation) =>
    AppStrings.adminInviteSubtitle(
      invitation.createdByName,
      AppStrings.adminInviteExpiresIn(invitation.expiresAt, DateTime.now()),
    );

String _nameOf(AdminUserSummary user) => user.isSelf
    ? '${user.displayName} ${AppStrings.adminUsersYou}'
    : user.displayName;

/// El servidor no manda correo en la lista: bajo el nombre va el usuario y, si
/// ha entrado alguna vez, cuándo.
String _subtitleOf(AdminUserSummary user) {
  final DateTime? seen = user.lastSeenAt;
  final String when = seen == null
      ? AppStrings.adminUsersNeverSignedIn
      : AppStrings.adminUsersLastSeen(
          DateTime.now().toUtc().difference(seen.toUtc()),
        );
  return '${user.username} · $when';
}

String _tagOf(AdminUserSummary user) => user.isDisabled
    ? AppStrings.adminUserDisabled
    : AppStrings.roleLabel(user.role);

Color _tagColorOf(AdminUserSummary user) => user.isDisabled
    ? AppColors.errorLight
    : switch (user.role) {
        Role.owner => AppColors.warningLight,
        Role.admin => AppColors.violetLight,
        Role.listener => AppColors.textMuted,
      };

/// Una espera no se parece a una pausa ni a un fallo (ui-feedback §3): texto
/// propio y, salvo con `reduceMotion`, un indicador.
class _UsersLoading extends StatelessWidget {
  const _UsersLoading();

  @override
  Widget build(BuildContext context) {
    final bool reduceMotion =
        MediaQuery.disableAnimationsOf(context) ||
        View.of(context).platformDispatcher.accessibilityFeatures.reduceMotion;
    return Semantics(
      liveRegion: true,
      label: AppStrings.adminUsersLoading,
      child: ExcludeSemantics(
        child: Row(
          children: <Widget>[
            if (!reduceMotion) ...<Widget>[
              const SizedBox(
                width: 16,
                height: 16,
                child: CircularProgressIndicator(strokeWidth: 2),
              ),
              const SizedBox(width: 12),
            ],
            const Text(AppStrings.adminUsersLoading, style: AppTypography.body),
          ],
        ),
      ),
    );
  }
}

/// Error persistente (no un aviso que se va), con «Try again» si reintentar
/// puede servir.
class _UsersError extends StatelessWidget {
  const _UsersError({required this.message, this.onRetry});

  final String message;
  final VoidCallback? onRetry;

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        Semantics(
          liveRegion: true,
          child: Text(
            message,
            style: AppTypography.body.copyWith(color: AppColors.errorLight),
          ),
        ),
        if (onRetry != null) ...<Widget>[
          const SizedBox(height: 14),
          SubPageAction(label: AppStrings.adminUsersRetry, onPressed: onRetry!),
        ],
      ],
    );
  }
}

/// D01 de escritorio: tabla «User · Role · Last seen».
class _UsersTable extends StatelessWidget {
  const _UsersTable({
    required this.users,
    required this.avatars,
    required this.onSelect,
    this.selectedUserId,
  });

  final List<AdminUserSummary> users;
  final List<Uint8List?> avatars;
  final String? selectedUserId;
  final ValueChanged<String> onSelect;

  static const int _userFlex = 5;
  static const int _roleFlex = 2;
  static const int _seenFlex = 3;

  @override
  Widget build(BuildContext context) {
    Widget header(String text, int flex) => Expanded(
      flex: flex,
      child: Text(
        text.toUpperCase(),
        style: AppTypography.overline.copyWith(color: AppColors.textFaint),
      ),
    );
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        Text(
          AppStrings.adminAccounts.toUpperCase(),
          style: AppTypography.overline.copyWith(color: AppColors.textFaint),
        ),
        const SizedBox(height: 9),
        ClipRRect(
          borderRadius: BorderRadius.circular(18),
          child: DecoratedBox(
            decoration: BoxDecoration(
              color: AppColors.surface,
              borderRadius: BorderRadius.circular(18),
              border: Border.all(color: AppColors.cardBorder),
            ),
            child: Column(
              children: <Widget>[
                Padding(
                  padding: const EdgeInsets.symmetric(
                    horizontal: 15,
                    vertical: 10,
                  ),
                  child: Row(
                    children: <Widget>[
                      header(AppStrings.adminUsersColumnUser, _userFlex),
                      header(AppStrings.adminUsersColumnRole, _roleFlex),
                      header(AppStrings.adminUsersColumnLastSeen, _seenFlex),
                    ],
                  ),
                ),
                for (int i = 0; i < users.length; i++)
                  _tableRow(users[i], i),
              ],
            ),
          ),
        ),
      ],
    );
  }

  Widget _tableRow(AdminUserSummary user, int index) {
    final DateTime? seen = user.lastSeenAt;
    final bool isSelected = user.userId == selectedUserId;
    return Material(
      type: MaterialType.transparency,
      child: InkWell(
        onTap: () => onSelect(user.userId),
        child: Container(
      constraints: const BoxConstraints(minHeight: 56),
      padding: const EdgeInsets.symmetric(horizontal: 15, vertical: 10),
      decoration: BoxDecoration(
        color: isSelected ? AppColors.tint(AppColors.violet, 0.14) : null,
        border: const Border(top: BorderSide(color: AppColors.rowDivider)),
      ),
      child: Row(
        children: <Widget>[
          Expanded(
            flex: _userFlex,
            child: Row(
              children: <Widget>[
                AccountTile(
                  initials: _initialsOf(user.displayName),
                  gradient: adminAvatarGradient(user.userId),
                  imageBytes: avatars[index],
                ),
                const SizedBox(width: 12),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: <Widget>[
                      Text(
                        _nameOf(user),
                        style: AppTypography.listTitle,
                        overflow: TextOverflow.ellipsis,
                      ),
                      Text(
                        user.username,
                        style: AppTypography.caption.copyWith(fontSize: 12),
                        overflow: TextOverflow.ellipsis,
                      ),
                    ],
                  ),
                ),
              ],
            ),
          ),
          Expanded(
            flex: _roleFlex,
            child: Align(
              alignment: Alignment.centerLeft,
              child: Container(
                padding: const EdgeInsets.symmetric(
                  horizontal: 10,
                  vertical: 5,
                ),
                decoration: BoxDecoration(
                  color: AppColors.tint(_tagColorOf(user), 0.16),
                  borderRadius: BorderRadius.circular(99),
                ),
                child: Text(
                  _tagOf(user),
                  style: AppTypography.badge.copyWith(
                    fontSize: 10.5,
                    letterSpacing: 0,
                    color: _tagColorOf(user),
                  ),
                ),
              ),
            ),
          ),
          Expanded(
            flex: _seenFlex,
            child: Text(
              seen == null
                  ? AppStrings.adminUsersNeverSignedIn
                  : AppStrings.accountSessionWhen(
                      DateTime.now().toUtc().difference(seen.toUtc()),
                    ),
              style: AppTypography.caption.copyWith(fontSize: 12.5),
            ),
          ),
        ],
      ),
      ),
      ),
    );
  }
}

/// D01 de escritorio: tabla «Invite · Role · Created by / expires».
class _InvitationsTable extends StatelessWidget {
  const _InvitationsTable({
    required this.invitations,
    required this.onSelect,
    this.selectedId,
  });

  final List<PendingInvitation> invitations;
  final String? selectedId;
  final ValueChanged<PendingInvitation> onSelect;

  static const int _inviteFlex = 5;
  static const int _roleFlex = 2;
  static const int _detailFlex = 5;

  @override
  Widget build(BuildContext context) {
    Widget header(String text, int flex) => Expanded(
      flex: flex,
      child: Text(
        text.toUpperCase(),
        style: AppTypography.overline.copyWith(color: AppColors.textFaint),
      ),
    );
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        Text(
          AppStrings.adminPendingInvites.toUpperCase(),
          style: AppTypography.overline.copyWith(color: AppColors.textFaint),
        ),
        const SizedBox(height: 9),
        ClipRRect(
          borderRadius: BorderRadius.circular(18),
          child: DecoratedBox(
            decoration: BoxDecoration(
              color: AppColors.surface,
              borderRadius: BorderRadius.circular(18),
              border: Border.all(color: AppColors.cardBorder),
            ),
            child: Column(
              children: <Widget>[
                Padding(
                  padding: const EdgeInsets.symmetric(
                    horizontal: 15,
                    vertical: 10,
                  ),
                  child: Row(
                    children: <Widget>[
                      header(AppStrings.adminInviteColumnInvite, _inviteFlex),
                      header(AppStrings.adminInviteColumnRole, _roleFlex),
                      header(
                        AppStrings.adminInviteColumnCreatedBy,
                        _detailFlex,
                      ),
                    ],
                  ),
                ),
                for (final PendingInvitation invitation in invitations)
                  _row(invitation),
              ],
            ),
          ),
        ),
      ],
    );
  }

  Widget _row(PendingInvitation invitation) {
    final Color roleColor = invitationRoleColor(invitation.role);
    return Material(
      type: MaterialType.transparency,
      child: InkWell(
        onTap: () => onSelect(invitation),
        child: Container(
          constraints: const BoxConstraints(minHeight: 56),
          padding: const EdgeInsets.symmetric(horizontal: 15, vertical: 10),
          decoration: BoxDecoration(
            color: invitation.id == selectedId
                ? AppColors.tint(AppColors.violet, 0.14)
                : null,
            border: const Border(top: BorderSide(color: AppColors.rowDivider)),
          ),
          child: Row(
            children: <Widget>[
              Expanded(
                flex: _inviteFlex,
                child: Text(
                  invitationTitle(invitation.role),
                  style: AppTypography.listTitle,
                  overflow: TextOverflow.ellipsis,
                ),
              ),
              Expanded(
                flex: _roleFlex,
                child: Align(
                  alignment: Alignment.centerLeft,
                  child: Container(
                    padding: const EdgeInsets.symmetric(
                      horizontal: 10,
                      vertical: 5,
                    ),
                    decoration: BoxDecoration(
                      color: AppColors.tint(roleColor, 0.16),
                      borderRadius: BorderRadius.circular(99),
                    ),
                    child: Text(
                      invitationRoleLabel(invitation.role),
                      style: AppTypography.badge.copyWith(
                        fontSize: 10.5,
                        letterSpacing: 0,
                        color: roleColor,
                      ),
                    ),
                  ),
                ),
              ),
              Expanded(
                flex: _detailFlex,
                child: Text(
                  AppStrings.adminInviteTableDetail(
                    invitation.createdByName,
                    AppStrings.adminInviteExpiresIn(
                      invitation.expiresAt,
                      DateTime.now(),
                    ),
                  ),
                  style: AppTypography.caption.copyWith(fontSize: 12.5),
                  overflow: TextOverflow.ellipsis,
                ),
              ),
            ],
          ),
        ),
      ),
    );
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
