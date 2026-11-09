/// Detalle de una cuenta en «Users and access», M24a-2 C2: móvil 05 / 05b y
/// escritorio D05 / D05b (`docs/design/m24a-*.html`).
///
/// Cada control sale de `actions[...]` del servidor: permitido, habilitado;
/// no permitido, deshabilitado **con el motivo escrito** (D-328.2). El cliente
/// no decide quién puede tocar a quién; solo lo refleja.
library;

import 'dart:async';
import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/layout_resolver.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_gradients.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../data/api/admin_users_repository.dart';
import '../../domain/user.dart';
import '../../state/admin_users.dart';
import '../../state/session_controller.dart';
import '../../state/toast_controller.dart';
import '../../ui/settings_group.dart';
import '../../ui/strings/app_strings.dart';
import '../profile/sub_page.dart';
import '../reauth/reauth_sheet.dart';
import 'admin_delete_user.dart';
import 'admin_make_owner.dart';
import 'admin_reset_link.dart';

/// Degradados de los avatares de usuario (`g1`, `g2`… del prototipo).
const List<String> adminAvatarGradients = <String>[
  'mix',
  'puppets',
  'zep',
  'gnr',
];

/// Las dos primeras letras del nombre, en mayúsculas: lo que lleva el cuadrado
/// de iniciales de una cuenta.
String adminInitialsOf(String name) =>
    name.length < 2 ? name.toUpperCase() : name.substring(0, 2).toUpperCase();

/// El degradado de una cuenta sale de su id, no de su posición: la misma
/// cuenta se ve igual en la lista y en el detalle. No usa `hashCode`, que
/// no es estable entre ejecuciones.
LinearGradient adminAvatarGradient(String userId) {
  int sum = 0;
  for (final int unit in userId.codeUnits) {
    sum = (sum * 31 + unit) & 0x7fffffff;
  }
  return AppGradients.cover(
    adminAvatarGradients[sum % adminAvatarGradients.length],
  );
}

const List<String> _months = <String>[
  'Jan',
  'Feb',
  'Mar',
  'Apr',
  'May',
  'Jun',
  'Jul',
  'Aug',
  'Sep',
  'Oct',
  'Nov',
  'Dec',
];

String _dateOf(DateTime when) {
  final DateTime local = when.toLocal();
  return '${_months[local.month - 1]} ${local.day}';
}

/// Pantalla móvil (05): ruta propia con «‹» y el nombre como título.
class AdminUserDetailScreen extends ConsumerWidget {
  const AdminUserDetailScreen({required this.userId, super.key});

  final String userId;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final AdminUserDetailResult? result = ref
        .watch(adminUserDetailProvider(userId))
        .value;
    final String title = result is AdminUserDetailLoaded
        ? result.detail.summary.displayName
        : AppStrings.adminUsersTitle;
    return SubPage(
      title: title,
      children: <Widget>[
        AdminUserDetailPanel(
          userId: userId,
          onDeleted: () {
            if (context.canPop()) {
              context.pop();
            }
          },
        ),
      ],
    );
  }
}

/// El contenido del detalle; en escritorio es el panel junto a la tabla.
class AdminUserDetailPanel extends ConsumerStatefulWidget {
  const AdminUserDetailPanel({
    required this.userId,
    required this.onDeleted,
    super.key,
  });

  final String userId;

  /// Tras borrar la cuenta: móvil vuelve atrás, escritorio cierra el panel.
  final VoidCallback onDeleted;

  @override
  ConsumerState<AdminUserDetailPanel> createState() =>
      _AdminUserDetailPanelState();
}

class _AdminUserDetailPanelState extends ConsumerState<AdminUserDetailPanel> {
  /// Qué control espera al servidor; los demás quedan quietos mientras tanto.
  String? _busyKey;

  /// Error persistente de la última acción, hasta la siguiente.
  String? _errorMessage;

  bool get _reduceMotion =>
      MediaQuery.disableAnimationsOf(context) ||
      View.of(context).platformDispatcher.accessibilityFeatures.reduceMotion;

  void _refresh() {
    ref.invalidate(adminUserDetailProvider(widget.userId));
    ref.invalidate(adminUsersProvider);
    // El servidor revoca las invitaciones del emisor que pierde autoridad
    // (desactivarlo, cambiar rol o permisos). Es `autoDispose`: si nadie la
    // escucha, invalidar no hace ninguna petición.
    ref.invalidate(adminInvitationsProvider);
  }

  Future<void> _run(
    String key,
    Future<AdminActionResult> Function(
      AdminUsersRepository repository,
      String baseUrl,
    )
    call,
    String doneMessage,
  ) async {
    final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
    if (baseUrl == null) {
      return;
    }
    setState(() {
      _busyKey = key;
      _errorMessage = null;
    });
    final AdminActionResult result = await call(
      ref.read(adminUsersRepositoryProvider),
      baseUrl,
    );
    if (!mounted) {
      return;
    }
    switch (result) {
      case AdminActionDone():
        _refresh();
        ref.read(toastControllerProvider.notifier).show(doneMessage);
        setState(() => _busyKey = null);
      case AdminActionRejected(:final int status, :final String? code):
        final bool stateChanged = status == 409 || status == 404;
        if (stateChanged) {
          _refresh();
        }
        setState(() {
          _busyKey = null;
          _errorMessage = stateChanged && status == 409
              ? '${AppStrings.adminUserReason(code)}. '
                    '${AppStrings.adminUserChangedElsewhere}'
              : AppStrings.adminUserReason(code);
        });
      case AdminActionFailure():
        setState(() {
          _busyKey = null;
          _errorMessage = AppStrings.adminUserActionFailed;
        });
    }
  }

  /// «Reset password»: emite el enlace (pidiendo la contraseña si el servidor
  /// lo exige) y lo enseña una sola vez.
  Future<void> _issueReset(
    AdminUserSummary user, {
    required bool isDesktop,
  }) async {
    final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
    if (baseUrl == null) {
      return;
    }
    setState(() {
      _busyKey = 'reset';
      _errorMessage = null;
    });
    final AdminUsersRepository repository = ref.read(
      adminUsersRepositoryProvider,
    );
    final CredentialResetResult? result =
        await runWithRecentReauth<CredentialResetResult>(
          context,
          () => repository.issueCredentialReset(
            baseUrl: baseUrl,
            userId: user.userId,
            clientBaseUrl: baseUrl,
          ),
          needsReauth: (CredentialResetResult r) =>
              r is CredentialResetReauthRequired,
        );
    if (!mounted) {
      return;
    }
    switch (result) {
      case null:
        // Canceló la hoja de contraseña: no pasa nada.
        setState(() => _busyKey = null);
      case CredentialResetIssued(:final IssuedCredentialReset reset):
        // El servidor ya anotó la emisión; lo que dependa se refresca aunque
        // el enlace se cierre enseguida.
        _refresh();
        setState(() => _busyKey = null);
        await showResetLinkResult(
          context,
          name: user.displayName,
          reset: reset,
          isDesktop: isDesktop,
        );
      case CredentialResetDenied(:final int status, :final String? code):
        final bool stateChanged = status == 409 || status == 404;
        if (stateChanged) {
          _refresh();
        }
        setState(() {
          _busyKey = null;
          _errorMessage = AppStrings.adminUserReason(code);
        });
      case CredentialResetReauthRequired():
      case CredentialResetFailure():
        setState(() {
          _busyKey = null;
          _errorMessage = AppStrings.adminUserActionFailed;
        });
    }
  }

  /// «Delete user…»: confirmación (07 / D07). La hoja se queda abierta con el
  /// error si el borrado no se hizo; si se hizo, se cierra y se sale de la ficha.
  Future<void> _confirmDelete(
    AdminUserSummary user, {
    required bool isDesktop,
  }) async {
    // El contenedor sobrevive al panel: si la ficha se desmonta con la hoja
    // abierta, el borrado igualmente invalida las listas y avisa.
    final ProviderContainer container = ProviderScope.containerOf(context);
    bool wasDeleted = false;
    await showDeleteUserConfirm(
      context,
      name: user.displayName,
      isDesktop: isDesktop,
      onConfirm: (BuildContext sheetContext) async {
        final String? error = await _deleteUser(container, user, sheetContext);
        wasDeleted = error == null;
        return error;
      },
    );
    // La hoja ya se ha cerrado sola: salir de la ficha no la deja huérfana.
    if (wasDeleted && mounted) {
      widget.onDeleted();
    }
  }

  Future<String?> _deleteUser(
    ProviderContainer container,
    AdminUserSummary user,
    BuildContext sheetContext,
  ) async {
    final String? baseUrl = container
        .read(sessionControllerProvider)
        .server
        ?.url;
    if (baseUrl == null) {
      return AppStrings.deleteUserFailed;
    }
    final AdminUsersRepository repository = container.read(
      adminUsersRepositoryProvider,
    );
    final DeleteUserResult? result =
        await runWithRecentReauth<DeleteUserResult>(
          sheetContext,
          () => repository.deleteUser(baseUrl: baseUrl, userId: user.userId),
          needsReauth: (DeleteUserResult r) => r is DeleteUserReauthRequired,
        );
    switch (result) {
      case null:
        return AppStrings.deleteUserReauthCancelled;
      case DeleteUserDone():
        container.invalidate(adminUsersProvider);
        container.invalidate(adminInvitationsProvider);
        container
            .read(toastControllerProvider.notifier)
            .show(AppStrings.deleteUserDoneToast(user.displayName));
        return null;
      case DeleteUserNotFound():
        container.invalidate(adminUsersProvider);
        return AppStrings.deleteUserNotFound;
      case DeleteUserLastOwner():
        return AppStrings.deleteUserLastOwner;
      case DeleteUserDenied(:final String? code):
        return AppStrings.adminUserReason(code);
      case DeleteUserUnavailable():
        return AppStrings.deleteUserUnavailable;
      case DeleteUserReauthRequired():
      case DeleteUserFailure():
        return AppStrings.deleteUserFailed;
    }
  }

  /// Sobre la propia cuenta no hay acciones administrativas, diga lo que diga
  /// el servidor.
  AdminAction _actionOf(AdminUserDetail detail, String name) {
    final AdminAction action = detail.action(name);
    if (detail.summary.isSelf && action.allowed) {
      return const AdminAction(allowed: false, reason: 'users.target_is_self');
    }
    return action;
  }

  @override
  Widget build(BuildContext context) {
    final AsyncValue<AdminUserDetailResult> async = ref.watch(
      adminUserDetailProvider(widget.userId),
    );
    void retry() => ref.invalidate(adminUserDetailProvider(widget.userId));
    // Interruptor y casilla piden un Material por encima; la columna de
    // escritorio no lo trae.
    return Material(
      type: MaterialType.transparency,
      child: _body(async, retry),
    );
  }

  Widget _body(AsyncValue<AdminUserDetailResult> async, VoidCallback retry) {
    return switch (async.value) {
      null =>
        async.hasError
            ? _Message(AppStrings.adminUsersLoadFailed, onRetry: retry)
            : _Loading(reduceMotion: _reduceMotion),
      AdminUserDetailLoaded(:final AdminUserDetail detail) => _content(detail),
      AdminUserDetailNotFound() => const _Message(AppStrings.adminUserNotFound),
      AdminUserDetailForbidden() => const _Message(
        AppStrings.adminUsersForbidden,
      ),
      AdminUserDetailUnavailable() => _Message(
        AppStrings.adminUsersUnavailable,
        onRetry: retry,
      ),
      AdminUserDetailFailure() => _Message(
        AppStrings.adminUsersLoadFailed,
        onRetry: retry,
      ),
    };
  }

  Widget _content(AdminUserDetail detail) {
    final AdminUserSummary user = detail.summary;
    final bool isOwner = user.role == Role.owner;
    final AdminAction changeRole = _actionOf(detail, 'change_role');
    final AdminAction toggle = _actionOf(
      detail,
      user.isDisabled ? 'enable' : 'disable',
    );
    final AdminAction editPermissions = _actionOf(detail, 'edit_permissions');
    final AdminAction resetPassword = _actionOf(detail, 'reset_password');
    final AdminAction makeOwner = _actionOf(detail, 'make_owner');
    final AdminAction delete = _actionOf(detail, 'delete');
    final bool isBusy = _busyKey != null;
    final Uint8List? photo = user.avatarVersion == null
        ? null
        : ref
              .watch(
                otherUserAvatarBytesProvider((
                  userId: user.userId,
                  version: user.avatarVersion!,
                )),
              )
              .value;
    final DateTime? seen = user.lastSeenAt;
    final String lastSeen = seen == null
        ? AppStrings.adminUserNeverSignedIn
        : AppStrings.adminUserLastSeenLine(
            AppStrings.accountSessionWhen(
              DateTime.now().toUtc().difference(seen.toUtc()),
            ),
          );
    // Una sola nota cuando el rol no se puede tocar: explica el conjunto.
    final String? note = !changeRole.allowed && changeRole.reason != null
        ? AppStrings.adminUserReason(changeRole.reason)
        : null;
    final Set<String> revoked = detail.revokedPermissions.toSet();

    final bool isDesktop =
        ref.watch(meloraShellProvider) == MeloraShell.desktop;
    // `.page` móvil gap 20, `.panel` de escritorio gap 18.
    final double gap = isDesktop ? 18 : 20;
    final Widget hero = Row(
      children: <Widget>[
        AccountTile(
          isBig: true,
          initials: user.displayName.length < 2
              ? user.displayName.toUpperCase()
              : user.displayName.substring(0, 2).toUpperCase(),
          gradient: adminAvatarGradient(user.userId),
          imageBytes: photo,
        ),
        const SizedBox(width: 15),
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              Text(
                user.isSelf
                    ? '${user.displayName} ${AppStrings.adminUsersYou}'
                    : user.displayName,
                style: AppTypography.listTitle.copyWith(
                  fontSize: 18,
                  fontWeight: FontWeight.w800,
                  letterSpacing: -0.5,
                ),
              ),
              Text(
                '${detail.email ?? AppStrings.adminUserNoEmail} · '
                '${AppStrings.roleLabel(user.role)} · '
                '${AppStrings.adminUserJoined(_dateOf(detail.createdAt))}',
                style: AppTypography.caption,
              ),
              Text(
                user.isDisabled
                    ? '${AppStrings.adminUserDisabled} · $lastSeen'
                    : lastSeen,
                style: AppTypography.caption.copyWith(
                  color: user.isDisabled
                      ? AppColors.errorLight
                      : AppColors.textMuted,
                ),
              ),
            ],
          ),
        ),
        PopupMenuButton<String>(
          tooltip: AppStrings.adminUserMoreActions,
          enabled: !isBusy,
          icon: const Icon(Icons.more_horiz, color: AppColors.textMuted),
          onSelected: (_) => _confirmDelete(user, isDesktop: isDesktop),
          itemBuilder: (_) => <PopupMenuEntry<String>>[
            PopupMenuItem<String>(
              value: 'delete',
              enabled: delete.allowed,
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                mainAxisSize: MainAxisSize.min,
                children: <Widget>[
                  Text(
                    AppStrings.adminUserDelete,
                    style: TextStyle(
                      color: delete.allowed
                          ? AppColors.errorLight
                          : AppColors.textFaint,
                    ),
                  ),
                  if (!delete.allowed)
                    Text(
                      AppStrings.adminUserReason(delete.reason),
                      style: AppTypography.caption,
                    ),
                ],
              ),
            ),
          ],
        ),
      ],
    );

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        // `.hero`: en móvil es una tarjeta; en el panel de escritorio, no.
        if (isDesktop)
          hero
        else
          Container(
            key: const ValueKey<String>('admin-detail-hero'),
            padding: const EdgeInsets.all(16),
            decoration: BoxDecoration(
              color: AppColors.surface,
              borderRadius: BorderRadius.circular(18),
              border: Border.all(color: AppColors.cardBorder),
            ),
            child: hero,
          ),
        if (_errorMessage != null) ...<Widget>[
          SizedBox(height: gap),
          _Note(_errorMessage!, isError: true),
        ],
        if (note != null) ...<Widget>[SizedBox(height: gap), _Note(note)],
        SizedBox(height: gap),
        const _Label(AppStrings.adminUserRole),
        Wrap(
          spacing: 8,
          runSpacing: 8,
          children: <Widget>[
            if (isOwner)
              _RoleChip(label: AppStrings.roleLabel(Role.owner), isOn: true)
            else
              for (final Role role in const <Role>[Role.listener, Role.admin])
                _RoleChip(
                  label: AppStrings.roleLabel(role),
                  isOn: user.role == role,
                  isBusy: _busyKey == 'role:${role.name}',
                  reduceMotion: _reduceMotion,
                  onTap: changeRole.allowed && !isBusy && user.role != role
                      ? () => _run(
                          'role:${role.name}',
                          (AdminUsersRepository repository, String baseUrl) =>
                              repository.changeRole(
                                baseUrl: baseUrl,
                                userId: user.userId,
                                role: role,
                              ),
                          AppStrings.adminUserRoleToast(role),
                        )
                      : null,
                  isDimmed: !changeRole.allowed,
                ),
          ],
        ),
        SizedBox(height: gap),
        _Card(
          rows: <Widget>[
            _Row(
              title: AppStrings.adminUserAccountActive,
              subtitle: toggle.allowed || toggle.reason == null
                  ? AppStrings.adminUserAccountActiveSub
                  : null,
              reason: toggle.allowed ? null : toggle.reason,
              isDisabled: !toggle.allowed,
              trailing: _busyKey == 'toggle'
                  ? _Busy(reduceMotion: _reduceMotion)
                  : Switch(
                      value: !user.isDisabled,
                      onChanged: toggle.allowed && !isBusy
                          ? (bool active) => _run(
                              'toggle',
                              (
                                AdminUsersRepository repository,
                                String baseUrl,
                              ) => active
                                  ? repository.enable(
                                      baseUrl: baseUrl,
                                      userId: user.userId,
                                    )
                                  : repository.disable(
                                      baseUrl: baseUrl,
                                      userId: user.userId,
                                    ),
                              active
                                  ? AppStrings.adminUserEnabledToast
                                  : AppStrings.adminUserDisabledToast,
                            )
                          : null,
                    ),
            ),
          ],
        ),
        if (detail.revocablePermissions.isNotEmpty) ...<Widget>[
          SizedBox(height: gap),
          const _Label(AppStrings.adminUserPermissions),
          _Card(
            rows: <Widget>[
              for (final String permission in detail.revocablePermissions)
                _Row(
                  title: AppStrings.adminPermissionLabel(permission),
                  reason: editPermissions.allowed
                      ? null
                      : editPermissions.reason,
                  isDisabled: !editPermissions.allowed,
                  trailing: _busyKey == 'permission:$permission'
                      ? _Busy(reduceMotion: _reduceMotion)
                      : Checkbox(
                          value: !revoked.contains(permission),
                          onChanged: editPermissions.allowed && !isBusy
                              ? (bool? granted) {
                                  final Set<String> next = <String>{...revoked};
                                  if (granted ?? false) {
                                    next.remove(permission);
                                  } else {
                                    next.add(permission);
                                  }
                                  _run(
                                    'permission:$permission',
                                    (
                                      AdminUsersRepository repository,
                                      String baseUrl,
                                    ) => repository.setRevokedPermissions(
                                      baseUrl: baseUrl,
                                      userId: user.userId,
                                      revoked: next.toList()..sort(),
                                    ),
                                    AppStrings.adminUserPermissionsToast,
                                  );
                                }
                              : null,
                        ),
                ),
            ],
          ),
        ],
        SizedBox(height: gap),
        _Card(
          rows: <Widget>[
            _Row(
              title: AppStrings.adminUserResetPassword,
              subtitle: AppStrings.adminUserResetPasswordSub,
              reason: resetPassword.allowed ? null : resetPassword.reason,
              isDisabled: !resetPassword.allowed,
              trailing: _busyKey == 'reset'
                  ? _Busy(reduceMotion: _reduceMotion)
                  : null,
              onTap: resetPassword.allowed && !isBusy
                  ? () => _issueReset(user, isDesktop: isDesktop)
                  : null,
            ),
            _Row(
              title: AppStrings.adminUserMakeOwner,
              subtitle: AppStrings.adminUserMakeOwnerSub(user.displayName),
              reason: makeOwner.allowed ? null : makeOwner.reason,
              isDisabled: !makeOwner.allowed,
              onTap: makeOwner.allowed && !isBusy
                  ? () => _confirmMakeOwner(user, isDesktop: isDesktop)
                  : null,
            ),
          ],
        ),
      ],
    );
  }

  /// «Make owner»: confirmación con contraseña (08 / D08). La hoja se queda
  /// abierta con el error si no se traspasó.
  Future<void> _confirmMakeOwner(
    AdminUserSummary user, {
    required bool isDesktop,
  }) {
    // El contenedor sobrevive al panel: si la ficha se desmonta con la hoja
    // abierta, el traspaso igualmente recarga el rol y avisa.
    final ProviderContainer container = ProviderScope.containerOf(context);
    return showMakeOwnerConfirm(
      context,
      name: user.displayName,
      isDesktop: isDesktop,
      onConfirm: (BuildContext sheetContext, String password) =>
          _transferOwnership(container, user, password),
    );
  }

  Future<MakeOwnerFailure?> _transferOwnership(
    ProviderContainer container,
    AdminUserSummary user,
    String password,
  ) async {
    final String? baseUrl = container
        .read(sessionControllerProvider)
        .server
        ?.url;
    if (baseUrl == null) {
      return const MakeOwnerFailure.banner(AppStrings.makeOwnerFailed);
    }
    final TransferOwnershipResult result = await container
        .read(adminUsersRepositoryProvider)
        .transferOwnership(
          baseUrl: baseUrl,
          userId: user.userId,
          currentPassword: password,
        );
    switch (result) {
      case TransferOwnershipDone():
        container.invalidate(adminUserDetailProvider(user.userId));
        container.invalidate(adminUsersProvider);
        container.invalidate(adminInvitationsProvider);
        // El traspaso terminó con el 204: la hoja no espera a `/me/bootstrap`
        // (hasta 8 s). El aviso sale tras el fotograma en que la hoja se cierra.
        final ToastController toast = container.read(
          toastControllerProvider.notifier,
        );
        WidgetsBinding.instance
          ..addPostFrameCallback(
            (_) => toast.show(AppStrings.makeOwnerDoneToast(user.displayName)),
          )
          ..scheduleFrame();
        // Rol y permisos propios: los menús pasan a Admin sin reiniciar. Sin
        // esperar, pero sin dejar el error sin tratar.
        unawaited(
          container
              .read(sessionControllerProvider.notifier)
              .reloadPermissions()
              .catchError((Object exception, StackTrace stackTrace) {
                FlutterError.reportError(
                  FlutterErrorDetails(
                    exception: exception,
                    stack: stackTrace,
                    library: 'admin_user_detail',
                    context: ErrorDescription(
                      'while reloading permissions after an ownership transfer',
                    ),
                  ),
                );
              }),
        );
        return null;
      case TransferOwnershipWrongPassword():
        return const MakeOwnerFailure.password(
          AppStrings.makeOwnerWrongPassword,
        );
      case TransferOwnershipNotFound():
        container.invalidate(adminUsersProvider);
        return const MakeOwnerFailure.banner(AppStrings.makeOwnerNotFound);
      case TransferOwnershipConflict(:final String? code):
        container.invalidate(adminUserDetailProvider(user.userId));
        return MakeOwnerFailure.banner(AppStrings.adminUserReason(code));
      case TransferOwnershipDenied(:final String? code):
        return MakeOwnerFailure.banner(AppStrings.adminUserReason(code));
      case TransferOwnershipUnavailable():
        return const MakeOwnerFailure.banner(AppStrings.makeOwnerUnavailable);
      case TransferOwnershipRateLimited():
        return const MakeOwnerFailure.banner(AppStrings.makeOwnerRateLimited);
      case TransferOwnershipFailure():
        return const MakeOwnerFailure.banner(AppStrings.makeOwnerFailed);
    }
  }
}

class _Loading extends StatelessWidget {
  const _Loading({required this.reduceMotion});

  final bool reduceMotion;

  @override
  Widget build(BuildContext context) {
    return Semantics(
      liveRegion: true,
      label: AppStrings.adminUserLoading,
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
            const Text(AppStrings.adminUserLoading, style: AppTypography.body),
          ],
        ),
      ),
    );
  }
}

class _Message extends StatelessWidget {
  const _Message(this.message, {this.onRetry});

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

/// Aviso que no se va solo: informativo (05b) o de error de la última acción.
class _Note extends ConsumerWidget {
  const _Note(this.text, {this.isError = false});

  final String text;
  final bool isError;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final bool isDesktop =
        ref.watch(meloraShellProvider) == MeloraShell.desktop;
    final Color color = isError ? AppColors.errorLight : AppColors.blueNote;
    final Color base = isError ? AppColors.errorLight : AppColors.blue;
    return Semantics(
      liveRegion: isError,
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 15, vertical: 13),
        decoration: BoxDecoration(
          color: AppColors.tint(base, isError ? 0.12 : 0.10),
          border: Border.all(
            color: AppColors.tint(base, isError ? 0.35 : 0.30),
          ),
          borderRadius: BorderRadius.circular(isDesktop ? 12 : 14),
        ),
        child: Text(
          text,
          style: AppTypography.caption.copyWith(
            color: color,
            height: 1.5,
            fontWeight: isError ? FontWeight.w600 : FontWeight.w500,
          ),
        ),
      ),
    );
  }
}

class _Label extends StatelessWidget {
  const _Label(this.text);

  final String text;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.only(bottom: 9),
      child: Text(
        text.toUpperCase(),
        style: AppTypography.overline.copyWith(
          fontSize: 11.5,
          color: AppColors.textFaint,
        ),
      ),
    );
  }
}

class _Card extends ConsumerWidget {
  const _Card({required this.rows});

  final List<Widget> rows;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final double radius = ref.watch(meloraShellProvider) == MeloraShell.desktop
        ? 16
        : 18;
    return ClipRRect(
      borderRadius: BorderRadius.circular(radius),
      child: DecoratedBox(
        decoration: BoxDecoration(
          color: AppColors.surface,
          borderRadius: BorderRadius.circular(radius),
          border: Border.all(color: AppColors.cardBorder),
        ),
        child: Column(
          children: <Widget>[
            for (int i = 0; i < rows.length; i++) ...<Widget>[
              if (i > 0) const Divider(height: 1, color: AppColors.rowDivider),
              rows[i],
            ],
          ],
        ),
      ),
    );
  }
}

/// Una fila de la tarjeta. Deshabilitada, atenuada y con el motivo debajo del
/// título (la clase `why` de 05b): el color no es lo único que la distingue.
class _Row extends ConsumerWidget {
  const _Row({
    required this.title,
    required this.isDisabled,
    this.subtitle,
    this.reason,
    this.trailing,
    this.onTap,
  });

  final String title;
  final String? subtitle;
  final String? reason;
  final bool isDisabled;
  final Widget? trailing;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final bool isDesktop =
        ref.watch(meloraShellProvider) == MeloraShell.desktop;
    final Widget content = Container(
      constraints: BoxConstraints(minHeight: isDesktop ? 60 : 58),
      padding: EdgeInsets.symmetric(
        horizontal: isDesktop ? 18 : 15,
        vertical: isDesktop ? 12 : 11,
      ),
      child: Row(
        children: <Widget>[
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                Text(
                  title,
                  style: AppTypography.listTitle.copyWith(fontSize: 14),
                ),
                const SizedBox(height: 3),
                if (reason != null)
                  Text(
                    AppStrings.adminUserReason(reason),
                    style: AppTypography.listSubtitle.copyWith(
                      color: AppColors.warningLight,
                    ),
                  )
                else if (subtitle != null)
                  Text(subtitle!, style: AppTypography.listSubtitle),
              ],
            ),
          ),
          const SizedBox(width: 12),
          trailing ??
              (onTap == null
                  ? const SizedBox.shrink()
                  : Text(
                      '›',
                      style: AppTypography.listTitle.copyWith(
                        fontSize: 16,
                        fontWeight: FontWeight.w700,
                        color: AppColors.textFaint,
                      ),
                    )),
        ],
      ),
    );
    return Opacity(
      opacity: isDisabled ? 0.5 : 1,
      child: onTap == null
          ? content
          : Material(
              color: Colors.transparent,
              child: InkWell(onTap: onTap, child: content),
            ),
    );
  }
}

class _RoleChip extends ConsumerWidget {
  const _RoleChip({
    required this.label,
    required this.isOn,
    this.onTap,
    this.isDimmed = false,
    this.isBusy = false,
    this.reduceMotion = false,
  });

  final String label;
  final bool isOn;
  final VoidCallback? onTap;
  final bool isDimmed;
  final bool isBusy;
  final bool reduceMotion;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final bool isDesktop =
        ref.watch(meloraShellProvider) == MeloraShell.desktop;
    // `.chip` / `.chip.on`: 12 px móvil, 12,5 px escritorio; el activo es azul.
    final Widget chip = Container(
      padding: isDesktop
          ? const EdgeInsets.symmetric(horizontal: 15, vertical: 9)
          : const EdgeInsets.symmetric(horizontal: 13, vertical: 8),
      decoration: BoxDecoration(
        color: isOn
            ? AppColors.tint(AppColors.blue, 0.2)
            : AppColors.cardBorder,
        borderRadius: BorderRadius.circular(99),
        border: isOn
            ? Border.all(color: AppColors.tint(AppColors.blue, 0.5))
            : null,
      ),
      child: isBusy
          ? _Busy(reduceMotion: reduceMotion)
          : Text(
              label,
              style: AppTypography.listTitle.copyWith(
                fontSize: isDesktop ? 12.5 : 12,
                fontWeight: FontWeight.w700,
                color: isOn ? AppColors.blueLight : AppColors.textSecondary,
              ),
            ),
    );
    return Semantics(
      button: true,
      selected: isOn,
      enabled: onTap != null,
      label: label,
      child: ExcludeSemantics(
        child: Opacity(
          opacity: isDimmed ? 0.45 : 1,
          child: onTap == null
              ? chip
              : GestureDetector(onTap: onTap, child: chip),
        ),
      ),
    );
  }
}

/// Espera en el propio control. Con `reduceMotion` no gira: dice «Saving…».
class _Busy extends StatelessWidget {
  const _Busy({required this.reduceMotion});

  final bool reduceMotion;

  @override
  Widget build(BuildContext context) {
    return Semantics(
      liveRegion: true,
      label: AppStrings.adminUserSaving,
      child: ExcludeSemantics(
        child: reduceMotion
            ? const Text(
                AppStrings.adminUserSaving,
                style: AppTypography.caption,
              )
            : const SizedBox(
                width: 18,
                height: 18,
                child: CircularProgressIndicator(strokeWidth: 2),
              ),
      ),
    );
  }
}
