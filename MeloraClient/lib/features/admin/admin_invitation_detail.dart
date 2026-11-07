/// Detalle de una invitación pendiente en «Users and access», M24a-3 C1:
/// móvil 03 y escritorio D03 (`docs/design/m24a-*.html`).
///
/// El servidor no tiene `GET` por id: la invitación sale de la lista. El enlace
/// no existe aquí a propósito, solo se enseña una vez al crear la invitación.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/layout_resolver.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../data/api/admin_invitations_repository.dart';
import '../../data/api/admin_users_repository.dart'
    show
        AdminActionDone,
        AdminActionFailure,
        AdminActionRejected,
        AdminActionResult;
import '../../domain/user.dart';
import '../../state/admin_users.dart';
import '../../state/session_controller.dart';
import '../../state/toast_controller.dart';
import '../../ui/melora_sheet.dart';
import '../../ui/strings/app_strings.dart';
import '../profile/sub_page.dart';

/// Etiqueta del rol de una invitación: el marco dice «User» para `listener`.
String invitationRoleLabel(Role role) => role == Role.admin
    ? AppStrings.adminInviteTagAdmin
    : AppStrings.adminInviteTagUser;

Color invitationRoleColor(Role role) =>
    role == Role.admin ? AppColors.violetLight : AppColors.textMuted;

String invitationTitle(Role role) => role == Role.admin
    ? AppStrings.adminInviteTitleAdmin
    : AppStrings.adminInviteTitleUser;

/// Pantalla móvil (03). Conserva la última invitación vista: tras un `404` la
/// lista ya no la trae, pero el aviso de error tiene que seguir donde estaba.
class AdminInvitationDetailScreen extends ConsumerStatefulWidget {
  const AdminInvitationDetailScreen({required this.invitationId, super.key});

  final String invitationId;

  @override
  ConsumerState<AdminInvitationDetailScreen> createState() =>
      _AdminInvitationDetailScreenState();
}

class _AdminInvitationDetailScreenState
    extends ConsumerState<AdminInvitationDetailScreen> {
  PendingInvitation? _lastSeen;

  @override
  Widget build(BuildContext context) {
    final AsyncValue<PendingInvitationsResult> async = ref.watch(
      adminInvitationsProvider,
    );
    final PendingInvitationsResult? result = async.value;
    if (result is PendingInvitationsLoaded) {
      for (final PendingInvitation invitation in result.invitations) {
        if (invitation.id == widget.invitationId) {
          _lastSeen = invitation;
        }
      }
    }
    final PendingInvitation? invitation = _lastSeen;
    return SubPage(
      title: AppStrings.adminInviteDetailTitle,
      children: <Widget>[
        if (invitation != null)
          AdminInvitationDetailPanel(
            key: ValueKey<String>(invitation.id),
            invitation: invitation,
            onRevoked: () {
              if (context.canPop()) {
                context.pop();
              }
            },
          )
        else if (result is PendingInvitationsForbidden)
          const _LoadError(message: AppStrings.adminInviteForbidden)
        else if (result is PendingInvitationsFailure ||
            result is PendingInvitationsUnavailable ||
            async.hasError)
          _LoadError(
            message: AppStrings.adminInviteLoadFailed,
            onRetry: () => ref.invalidate(adminInvitationsProvider),
          )
        else if (result == null)
          const Text(AppStrings.adminUsersLoading, style: AppTypography.body)
        else
          const Text(
            AppStrings.adminInviteGone,
            style: TextStyle(color: AppColors.errorLight),
          ),
      ],
    );
  }
}

/// Fallo de carga persistente, con «Try again» si reintentar puede servir.
class _LoadError extends StatelessWidget {
  const _LoadError({required this.message, this.onRetry});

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

/// El contenido del detalle; en escritorio es el panel junto a la tabla.
class AdminInvitationDetailPanel extends ConsumerStatefulWidget {
  const AdminInvitationDetailPanel({
    required this.invitation,
    required this.onRevoked,
    super.key,
  });

  final PendingInvitation invitation;

  /// Tras un `204`: móvil vuelve atrás, escritorio cierra el panel.
  final VoidCallback onRevoked;

  @override
  ConsumerState<AdminInvitationDetailPanel> createState() =>
      _AdminInvitationDetailPanelState();
}

class _AdminInvitationDetailPanelState
    extends ConsumerState<AdminInvitationDetailPanel> {
  bool _isRevoking = false;

  /// Tras un `404` no hay nada que revocar: el botón desaparece y queda el
  /// aviso, que no se va solo.
  bool _isGone = false;
  String? _errorMessage;

  /// Revocar no se puede deshacer, así que siempre pasa por confirmación.
  void _confirm() {
    if (_isRevoking) {
      return;
    }
    showMeloraSheet<void>(
      context: context,
      title: AppStrings.adminInviteRevokeConfirmTitle,
      subtitle: AppStrings.adminInviteRevokeConfirmBody,
      cancelOnMobile: true,
      children: <Widget>[
        SheetRow(
          title: AppStrings.adminInviteRevoke,
          destructive: true,
          onTap: () {
            closeMeloraSheet(context);
            _revoke();
          },
        ),
      ],
    );
  }

  Future<void> _revoke() async {
    final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
    if (baseUrl == null || _isRevoking) {
      return;
    }
    setState(() {
      _isRevoking = true;
      _errorMessage = null;
    });
    final AdminActionResult result = await ref
        .read(adminInvitationsRepositoryProvider)
        .revoke(baseUrl: baseUrl, invitationId: widget.invitation.id);
    if (!mounted) {
      return;
    }
    switch (result) {
      case AdminActionDone():
        ref.invalidate(adminInvitationsProvider);
        ref
            .read(toastControllerProvider.notifier)
            .show(AppStrings.adminInviteRevokedToast);
        setState(() => _isRevoking = false);
        widget.onRevoked();
      case AdminActionRejected(:final int status) when status == 404:
        ref.invalidate(adminInvitationsProvider);
        setState(() {
          _isRevoking = false;
          _isGone = true;
          _errorMessage = AppStrings.adminInviteGone;
        });
      case AdminActionRejected():
      case AdminActionFailure():
        setState(() {
          _isRevoking = false;
          _errorMessage = AppStrings.adminInviteRevokeFailed;
        });
    }
  }

  @override
  Widget build(BuildContext context) {
    final PendingInvitation invitation = widget.invitation;
    final bool isDesktop =
        ref.watch(meloraShellProvider) == MeloraShell.desktop;
    final double gap = isDesktop ? 18 : 20;
    final double radius = isDesktop ? 16 : 18;
    final DateTime now = DateTime.now();
    return Material(
      type: MaterialType.transparency,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: <Widget>[
          if (isDesktop) ...<Widget>[
            Text(
              AppStrings.adminInviteDetailTitle,
              style: AppTypography.listTitle.copyWith(
                fontSize: 22,
                fontWeight: FontWeight.w800,
                letterSpacing: -0.5,
              ),
            ),
            SizedBox(height: gap),
          ],
          ClipRRect(
            borderRadius: BorderRadius.circular(radius),
            child: DecoratedBox(
              decoration: BoxDecoration(
                color: AppColors.surface,
                borderRadius: BorderRadius.circular(radius),
                border: Border.all(color: AppColors.cardBorder),
              ),
              child: Column(
                children: <Widget>[
                  _DetailRow(
                    title: AppStrings.adminUserRole,
                    trailing: Text(
                      invitationRoleLabel(invitation.role),
                      style: AppTypography.badge.copyWith(
                        fontSize: 10.5,
                        letterSpacing: 0,
                        color: invitationRoleColor(invitation.role),
                      ),
                    ),
                  ),
                  const Divider(height: 1, color: AppColors.rowDivider),
                  _DetailRow(
                    title: AppStrings.adminInviteCreatedBy,
                    trailing: _Value(invitation.createdByName),
                  ),
                  const Divider(height: 1, color: AppColors.rowDivider),
                  _DetailRow(
                    title: AppStrings.adminInviteCreatedRow,
                    trailing: _Value(
                      AppStrings.adminInviteCreatedAt(invitation.createdAt),
                    ),
                  ),
                  const Divider(height: 1, color: AppColors.rowDivider),
                  _DetailRow(
                    title: AppStrings.adminInviteExpires,
                    subtitle: AppStrings.adminInviteExpiresIn(
                      invitation.expiresAt,
                      now,
                    ),
                  ),
                ],
              ),
            ),
          ),
          SizedBox(height: gap),
          _Note(AppStrings.adminInviteLinkNote, radius: isDesktop ? 12 : 14),
          if (_errorMessage != null) ...<Widget>[
            SizedBox(height: gap),
            _Note(_errorMessage!, radius: isDesktop ? 12 : 14, isError: true),
          ],
          if (!_isGone) ...<Widget>[
            SizedBox(height: gap),
            Semantics(
              liveRegion: true,
              child: SubPageAction(
                // La espera se dice con texto, sin animación: no se parece a
                // una pausa ni a un fallo y no depende de `reduceMotion`.
                label: _isRevoking
                    ? AppStrings.adminInviteRevoking
                    : AppStrings.adminInviteRevoke,
                style: SubPageActionStyle.destructive,
                onPressed: _confirm,
              ),
            ),
          ],
        ],
      ),
    );
  }
}

class _DetailRow extends StatelessWidget {
  const _DetailRow({required this.title, this.subtitle, this.trailing});

  final String title;
  final String? subtitle;
  final Widget? trailing;

  @override
  Widget build(BuildContext context) {
    return Container(
      constraints: const BoxConstraints(minHeight: 58),
      padding: const EdgeInsets.symmetric(horizontal: 15, vertical: 11),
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
                if (subtitle != null) ...<Widget>[
                  const SizedBox(height: 3),
                  Text(subtitle!, style: AppTypography.listSubtitle),
                ],
              ],
            ),
          ),
          ?trailing,
        ],
      ),
    );
  }
}

class _Value extends StatelessWidget {
  const _Value(this.text);

  final String text;

  @override
  Widget build(BuildContext context) => Text(
    text,
    style: AppTypography.caption.copyWith(color: AppColors.textSecondary),
  );
}

/// Aviso que no se va solo: informativo (azul) o de error de la última acción.
class _Note extends StatelessWidget {
  const _Note(this.text, {required this.radius, this.isError = false});

  final String text;
  final double radius;
  final bool isError;

  @override
  Widget build(BuildContext context) {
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
          borderRadius: BorderRadius.circular(radius),
        ),
        child: Text(
          text,
          style: AppTypography.caption.copyWith(
            color: isError ? AppColors.errorLight : AppColors.blueNote,
            height: 1.5,
            fontWeight: isError ? FontWeight.w600 : FontWeight.w500,
          ),
        ),
      ),
    );
  }
}
