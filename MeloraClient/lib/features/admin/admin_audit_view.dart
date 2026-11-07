/// Registro de auditoría (M24a-2 C4): móvil 11 y escritorio D11, solo lectura.
///
/// La frase de cada evento se compone aquí, a partir de `action`, el actor y el
/// destino que manda el servidor. Nunca se muestra un valor que el servidor no
/// envió: de un correo o un nombre antiguo solo consta que cambió, y de una
/// persona seudonimizada solo su seudónimo.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/layout_resolver.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../data/api/admin_audit_repository.dart';
import '../../domain/user.dart';
import '../../state/admin_audit.dart';
import '../../ui/filter_chips.dart';
import '../../ui/settings_group.dart';
import '../../ui/strings/app_strings.dart';
import '../profile/sub_page.dart';

/// Orden de los chips, el del marco 11.
const List<AuditFilter> _chipOrder = <AuditFilter>[
  AuditFilter.all,
  AuditFilter.invites,
  AuditFilter.accounts,
  AuditFilter.signIns,
  AuditFilter.lastSevenDays,
];

String _filterLabel(AuditFilter filter) => switch (filter) {
  AuditFilter.all => AppStrings.auditFilterAll,
  AuditFilter.invites => AppStrings.auditFilterInvites,
  AuditFilter.accounts => AppStrings.auditFilterAccounts,
  AuditFilter.signIns => AppStrings.auditFilterSignIns,
  AuditFilter.lastSevenDays => AppStrings.auditFilterLastSevenDays,
};

/// Nombre con el que se muestra a una persona, o `null` si el servidor no
/// mandó ninguno.
String? _nameOf(AuditPerson? person) {
  if (person == null) {
    return null;
  }
  final String? pseudonym = person.pseudonym;
  if (pseudonym != null) {
    return AppStrings.auditPseudonymized(pseudonym);
  }
  return person.displayName;
}

String _actorOf(AuditEvent event) =>
    _nameOf(event.actor) ??
    (event.actorKind == 'system'
        ? AppStrings.auditSystem
        : AppStrings.auditUnknownPerson);

/// Destino para la columna y la línea de apoyo: la persona si la hay y, si no,
/// el tipo de recurso. `null` si el evento no tiene destino.
String? _targetOf(AuditEvent event) =>
    _nameOf(event.targetUser) ?? event.resource?.type;

String? _roleLabelOf(Object? value) => switch (value) {
  'owner' => AppStrings.roleLabel(Role.owner),
  'admin' => AppStrings.roleLabel(Role.admin),
  'listener' => AppStrings.roleLabel(Role.listener),
  _ => null,
};

int? _countOf(Object? value) => value is int ? value : null;

/// Frase del evento: «joel disabled account luis». Una acción que este
/// cliente no conoce cae a «actor · action».
String auditSentence(AuditEvent event) {
  final String actor = _actorOf(event);
  final String target =
      _nameOf(event.targetUser) ?? AppStrings.auditUnknownPerson;
  final Map<String, dynamic> summary = event.changeSummary;
  return switch (event.action) {
    'users.disable' => AppStrings.auditDisabled(actor, target),
    'users.enable' => AppStrings.auditEnabled(actor, target),
    'users.role.change' => AppStrings.auditRoleChanged(
      actor,
      target,
      _roleLabelOf(summary['role_before']),
      _roleLabelOf(summary['role_after']),
    ),
    'users.permissions.change' => AppStrings.auditPermissionsChanged(
      actor,
      target,
      _countOf(summary['permissions_revoked_count']),
      _countOf(summary['permissions_restored_count']),
    ),
    'users.email.changed' => AppStrings.auditChangedOwn(
      actor,
      AppStrings.auditOwnEmail,
    ),
    'users.password.changed' => AppStrings.auditChangedOwn(
      actor,
      AppStrings.auditOwnPassword,
    ),
    'users.profile.changed' => AppStrings.auditChangedOwn(
      actor,
      switch (summary['field']) {
        'display_name' => AppStrings.auditOwnDisplayName,
        'avatar' => AppStrings.auditOwnAvatar,
        _ => AppStrings.auditOwnProfile,
      },
    ),
    'users.create' => AppStrings.auditCreated(actor, _nameOf(event.targetUser)),
    'users.delete' => AppStrings.auditDeleted(actor, _nameOf(event.targetUser)),
    'auth.session.revoked' => AppStrings.auditSessionsRevoked(
      actor,
      _countOf(summary['revoked_count']),
    ),
    'invitations.create' => AppStrings.auditInviteCreated(
      actor,
      summary['role'],
    ),
    'invitations.revoke' => AppStrings.auditInviteRevoked(
      actor,
      summary['role'],
      summary['cause'],
    ),
    'invitations.redeem' => AppStrings.auditInviteRedeemed(actor),
    _ => AppStrings.auditGeneric(actor, event.action),
  };
}

/// «Today, 10:42», «Yesterday, 21:03» o «Nov 4, 18:30» (con año si no es el
/// actual).
String auditWhen(DateTime occurredAt, DateTime now) {
  final DateTime when = occurredAt.toLocal();
  final DateTime today = DateTime(now.year, now.month, now.day);
  final DateTime day = DateTime(when.year, when.month, when.day);
  final String time =
      '${when.hour.toString().padLeft(2, '0')}:'
      '${when.minute.toString().padLeft(2, '0')}';
  final int daysAgo = today.difference(day).inDays;
  if (daysAgo == 0) {
    return '${AppStrings.historyToday}, $time';
  }
  if (daysAgo == 1) {
    return '${AppStrings.historyYesterday}, $time';
  }
  final String date = '${AppStrings.auditMonths[when.month - 1]} ${when.day}';
  return when.year == now.year ? '$date, $time' : '$date, ${when.year}, $time';
}

class AdminAuditView extends ConsumerWidget {
  const AdminAuditView({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final AdminAuditState audit = ref.watch(adminAuditProvider);
    final AdminAuditController controller = ref.read(
      adminAuditProvider.notifier,
    );
    final MeloraShell shell = ref.watch(meloraShellProvider);

    return SubPage(
      title: AppStrings.auditTitle,
      lead: AppStrings.auditLead,
      isAdmin: true,
      children: <Widget>[
        FilterChips(
          labels: <String>[
            for (final AuditFilter f in _chipOrder) _filterLabel(f),
          ],
          selectedIndex: _chipOrder.indexOf(audit.filter),
          onSelected: (int index) => controller.select(_chipOrder[index]),
          shell: shell,
        ),
        ..._body(audit, controller, shell),
      ],
    );
  }

  List<Widget> _body(
    AdminAuditState audit,
    AdminAuditController controller,
    MeloraShell shell,
  ) {
    if (audit.isLoading) {
      return const <Widget>[_AuditLoading(label: AppStrings.auditLoading)];
    }
    if (audit.events.isEmpty) {
      final AuditPageResult? failure = audit.failure;
      if (failure == null) {
        return const <Widget>[
          Text(AppStrings.auditEmpty, style: AppTypography.body),
        ];
      }
      return <Widget>[
        _AuditError(
          message: _messageOf(failure),
          onRetry: failure is AuditPageForbidden ? null : controller.retry,
        ),
      ];
    }
    final DateTime now = DateTime.now();
    return <Widget>[
      if (shell == MeloraShell.desktop)
        _AuditTable(events: audit.events, now: now)
      else
        SettingsGroup(
          shell: MeloraShell.mobile,
          rows: <SettingsRow>[
            for (final AuditEvent event in audit.events)
              SettingsRow.label(
                label: auditSentence(event),
                subtitle: AppStrings.auditSubtitle(
                  auditWhen(event.occurredAt, now),
                  _actorOf(event),
                  _targetOf(event),
                ),
              ),
          ],
        ),
      if (audit.isLoadingMore)
        const _AuditLoading(label: AppStrings.auditLoadingMore)
      else ...<Widget>[
        if (audit.failure != null)
          const _AuditError(message: AppStrings.auditLoadMoreFailed),
        if (audit.hasMore)
          SubPageAction(
            label: AppStrings.auditLoadMore,
            onPressed: controller.loadMore,
          ),
      ],
    ];
  }

  static String _messageOf(AuditPageResult failure) => switch (failure) {
    AuditPageForbidden() => AppStrings.auditForbidden,
    AuditPageUnavailable() => AppStrings.auditUnavailable,
    _ => AppStrings.auditLoadFailed,
  };
}

/// D11: tabla «When · Event · Actor · Target».
class _AuditTable extends StatelessWidget {
  const _AuditTable({required this.events, required this.now});

  final List<AuditEvent> events;
  final DateTime now;

  static const int _whenFlex = 3;
  static const int _eventFlex = 6;
  static const int _actorFlex = 2;
  static const int _targetFlex = 3;

  @override
  Widget build(BuildContext context) {
    Widget header(String text, int flex) => Expanded(
      flex: flex,
      child: Text(
        text.toUpperCase(),
        style: AppTypography.overline.copyWith(color: AppColors.textFaint),
      ),
    );
    Widget cell(String text, int flex, {bool strong = false}) => Expanded(
      flex: flex,
      child: Text(
        text,
        style: strong
            ? AppTypography.listTitle.copyWith(fontSize: 13.5)
            : AppTypography.caption.copyWith(fontSize: 12.5),
      ),
    );
    return ClipRRect(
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
              padding: const EdgeInsets.symmetric(horizontal: 15, vertical: 10),
              child: Row(
                children: <Widget>[
                  header(AppStrings.auditColumnWhen, _whenFlex),
                  header(AppStrings.auditColumnEvent, _eventFlex),
                  header(AppStrings.auditColumnActor, _actorFlex),
                  header(AppStrings.auditColumnTarget, _targetFlex),
                ],
              ),
            ),
            for (final AuditEvent event in events)
              Container(
                constraints: const BoxConstraints(minHeight: 48),
                padding: const EdgeInsets.symmetric(
                  horizontal: 15,
                  vertical: 10,
                ),
                decoration: const BoxDecoration(
                  border: Border(top: BorderSide(color: AppColors.rowDivider)),
                ),
                child: Row(
                  children: <Widget>[
                    cell(auditWhen(event.occurredAt, now), _whenFlex),
                    cell(auditSentence(event), _eventFlex, strong: true),
                    cell(_actorOf(event), _actorFlex),
                    cell(_targetOf(event) ?? '', _targetFlex),
                  ],
                ),
              ),
          ],
        ),
      ),
    );
  }
}

/// Una espera no se parece a una pausa ni a un fallo (ui-feedback §3): texto
/// propio y, salvo con `reduceMotion`, un indicador.
class _AuditLoading extends StatelessWidget {
  const _AuditLoading({required this.label});

  final String label;

  @override
  Widget build(BuildContext context) {
    final bool reduceMotion =
        MediaQuery.disableAnimationsOf(context) ||
        View.of(context).platformDispatcher.accessibilityFeatures.reduceMotion;
    return Semantics(
      liveRegion: true,
      label: label,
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
            Text(label, style: AppTypography.body),
          ],
        ),
      ),
    );
  }
}

/// Error persistente (no un aviso que se va), con «Try again» si reintentar
/// puede servir.
class _AuditError extends StatelessWidget {
  const _AuditError({required this.message, this.onRetry});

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
          SubPageAction(label: AppStrings.auditRetry, onPressed: onRetry!),
        ],
      ],
    );
  }
}
