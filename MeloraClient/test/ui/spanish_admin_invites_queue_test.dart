// M30 idioma, tramo 18: invitaciones pendientes, crear invitación y principio
// de la cola de descargas del servidor (ADR-0045).

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/ui/strings/app_catalog.dart';
import 'package:melora_client/ui/strings/app_strings.dart';
import 'package:melora_client/ui/strings/spanish.dart';

void main() {
  tearDown(() {
    AppCatalog.activate(AppLocale.english);
    AppCatalog.replaceSpanish(spanishTable);
  });

  test('invitaciones y cola, en español', () {
    AppCatalog.activate(AppLocale.spanish);

    expect(AppStrings.adminPendingInvites, 'Invitaciones pendientes');
    expect(AppStrings.adminInviteTagUser, 'Oyente');
    expect(AppStrings.adminInviteTagAdmin, 'Admin');
    expect(AppStrings.adminInviteColumnInvite, 'Invitación');
    expect(AppStrings.inviteCreateButton, 'Invitar usuario');
    expect(AppStrings.inviteExpiry7Days, '7 días');
    expect(AppStrings.adminQueueTitle, 'Cola de descargas del servidor');
    expect(AppStrings.adminPauseQueueSub, 'Afecta a todas las cuentas');
    expect(
      AppStrings.adminInviteSubtitle('joel', 'en 6 días'),
      'Creada por joel · caduca en 6 días',
    );
    expect(AppStrings.inviteExpiresSingleUse(1), 'en 24 h · de un solo uso');
    expect(AppStrings.inviteExpiresSingleUse(7), 'en 7 días · de un solo uso');
    expect(AppStrings.adminQueueSub(1), 'Todos los usuarios · 1 trabajo');
    expect(AppStrings.adminQueueSub(3), 'Todos los usuarios · 3 trabajos');
    expect(AppStrings.adminJobCount(2), '2 trabajos');
    expect(
      AppStrings.adminPauseQueueSubPausedBy('10:30', null),
      'Afecta a todas las cuentas · en pausa por una cuenta eliminada desde '
      'las 10:30',
    );
    final DateTime now = DateTime(2026, 12, 3, 12);
    expect(
      AppStrings.adminInviteExpiresIn(
        now.add(const Duration(minutes: 12)),
        now,
      ),
      'en 12 min',
    );
    expect(
      AppStrings.adminInviteExpiresIn(now.add(const Duration(days: 6)), now),
      'en 6 días',
    );
    expect(AppStrings.adminUserReason('users.target_is_self'), 'Eres tú');
  });

  test('el inglés sale idéntico en lo recompuesto', () {
    AppCatalog.activate(AppLocale.english);

    expect(AppStrings.adminInviteTagUser, 'User');
    expect(AppStrings.adminInviteColumnInvite, 'Invite');
    expect(
      AppStrings.adminInviteSubtitle('joel', 'in 6 days'),
      'Created by joel · expires in 6 days',
    );
    expect(AppStrings.inviteExpiresSingleUse(1), 'in 24 h · single use');
    expect(AppStrings.inviteExpiresSingleUse(7), 'in 7 days · single use');
    expect(AppStrings.adminQueueSub(1), 'All users · 1 job');
    expect(AppStrings.adminQueueSub(3), 'All users · 3 jobs');
    expect(
      AppStrings.adminPauseQueueSubPausedBy('10:30', 'luis'),
      'Affects every account · paused by luis at 10:30',
    );
    expect(
      AppStrings.adminPauseQueueSubPausedBy('10:30', null),
      'Affects every account · paused by a deleted account at 10:30',
    );
    expect(
      AppStrings.adminUsersLastSeen(const Duration(seconds: 5)),
      'last seen now',
    );
    expect(
      AppStrings.adminUserReason('journal.unavailable'),
      'The audit log is unavailable, so nothing was changed. Try again in a '
      'moment.',
    );
    expect(
      AppStrings.adminInviteLinkNote,
      'For security the link cannot be shown again. If it was lost, revoke '
      'this invite and create a new one.',
    );
  });
}
