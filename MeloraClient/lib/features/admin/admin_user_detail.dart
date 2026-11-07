/// Detalle de una cuenta en «Users and access», M24a-2 C2: móvil 05 / 05b y
/// escritorio D05 / D05b (`docs/design/m24a-*.html`).
///
/// Cada control sale de `actions[...]` del servidor: permitido, habilitado;
/// no permitido, deshabilitado **con el motivo escrito** (D-328.2). El cliente
/// no decide quién puede tocar a quién; solo lo refleja.
library;

import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/theme/app_colors.dart';
import '../../app/theme/app_gradients.dart';
import '../../app/theme/app_typography.dart';
import '../../data/api/admin_users_repository.dart';
import '../../domain/user.dart';
import '../../state/admin_users.dart';
import '../../state/session_controller.dart';
import '../../state/toast_controller.dart';
import '../../ui/settings_group.dart';
import '../../ui/strings/app_strings.dart';
import '../profile/sub_page.dart';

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
      children: <Widget>[AdminUserDetailPanel(userId: userId)],
    );
  }
}

/// El contenido del detalle; en escritorio es el panel junto a la tabla.
class AdminUserDetailPanel extends ConsumerStatefulWidget {
  const AdminUserDetailPanel({required this.userId, super.key});

  final String userId;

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

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        Row(
          children: <Widget>[
            AccountTile(
              initials: user.displayName.length < 2
                  ? user.displayName.toUpperCase()
                  : user.displayName.substring(0, 2).toUpperCase(),
              gradient: AppGradients.cover('puppets'),
              imageBytes: photo,
            ),
            const SizedBox(width: 12),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: <Widget>[
                  Text(
                    user.isSelf
                        ? '${user.displayName} ${AppStrings.adminUsersYou}'
                        : user.displayName,
                    style: AppTypography.listTitle,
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
              onSelected: (_) => ref
                  .read(toastControllerProvider.notifier)
                  .show(AppStrings.adminUserNotAvailableYet),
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
        ),
        if (_errorMessage != null) ...<Widget>[
          const SizedBox(height: 14),
          _Note(_errorMessage!, isError: true),
        ],
        if (note != null) ...<Widget>[const SizedBox(height: 14), _Note(note)],
        const SizedBox(height: 20),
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
        const SizedBox(height: 20),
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
          const SizedBox(height: 20),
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
        const SizedBox(height: 20),
        _Card(
          rows: <Widget>[
            _Row(
              title: AppStrings.adminUserResetPassword,
              subtitle: AppStrings.adminUserResetPasswordSub,
              reason: resetPassword.allowed ? null : resetPassword.reason,
              isDisabled: !resetPassword.allowed,
              onTap: resetPassword.allowed && !isBusy ? _notYet : null,
            ),
            _Row(
              title: AppStrings.adminUserMakeOwner,
              subtitle: AppStrings.adminUserMakeOwnerSub(user.displayName),
              reason: makeOwner.allowed ? null : makeOwner.reason,
              isDisabled: !makeOwner.allowed,
              onTap: makeOwner.allowed && !isBusy ? _notYet : null,
            ),
          ],
        ),
      ],
    );
  }

  void _notYet() => ref
      .read(toastControllerProvider.notifier)
      .show(AppStrings.adminUserNotAvailableYet);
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
class _Note extends StatelessWidget {
  const _Note(this.text, {this.isError = false});

  final String text;
  final bool isError;

  @override
  Widget build(BuildContext context) {
    final Color color = isError ? AppColors.errorLight : AppColors.blueLight;
    return Semantics(
      liveRegion: isError,
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 12),
        decoration: BoxDecoration(
          color: AppColors.tint(color, 0.12),
          borderRadius: BorderRadius.circular(12),
        ),
        child: Text(text, style: AppTypography.body.copyWith(color: color)),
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
        style: AppTypography.overline.copyWith(color: AppColors.textFaint),
      ),
    );
  }
}

class _Card extends StatelessWidget {
  const _Card({required this.rows});

  final List<Widget> rows;

  @override
  Widget build(BuildContext context) {
    return ClipRRect(
      borderRadius: BorderRadius.circular(18),
      child: DecoratedBox(
        decoration: BoxDecoration(
          color: AppColors.surface,
          borderRadius: BorderRadius.circular(18),
          border: Border.all(color: AppColors.cardBorder),
        ),
        child: Column(children: rows),
      ),
    );
  }
}

/// Una fila de la tarjeta. Deshabilitada, atenuada y con el motivo debajo del
/// título (la clase `why` de 05b): el color no es lo único que la distingue.
class _Row extends StatelessWidget {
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
  Widget build(BuildContext context) {
    final Widget content = Container(
      constraints: const BoxConstraints(minHeight: 56),
      padding: const EdgeInsets.symmetric(horizontal: 15, vertical: 10),
      child: Row(
        children: <Widget>[
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                Text(title, style: AppTypography.listTitle),
                if (reason != null)
                  Text(
                    AppStrings.adminUserReason(reason),
                    style: AppTypography.caption.copyWith(
                      color: AppColors.warningLight,
                    ),
                  )
                else if (subtitle != null)
                  Text(subtitle!, style: AppTypography.caption),
              ],
            ),
          ),
          trailing ??
              (onTap == null
                  ? const SizedBox.shrink()
                  : const Text('›', style: AppTypography.body)),
        ],
      ),
    );
    return Opacity(
      opacity: isDisabled ? 0.55 : 1,
      child: onTap == null
          ? content
          : Material(
              color: Colors.transparent,
              child: InkWell(onTap: onTap, child: content),
            ),
    );
  }
}

class _RoleChip extends StatelessWidget {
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
  Widget build(BuildContext context) {
    final Widget chip = Container(
      padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 9),
      decoration: BoxDecoration(
        color: isOn
            ? AppColors.tint(AppColors.violet, 0.28)
            : AppColors.surface,
        borderRadius: BorderRadius.circular(99),
        border: Border.all(
          color: isOn ? AppColors.violetLight : AppColors.cardBorder,
        ),
      ),
      child: isBusy
          ? _Busy(reduceMotion: reduceMotion)
          : Text(label, style: AppTypography.listTitle),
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
