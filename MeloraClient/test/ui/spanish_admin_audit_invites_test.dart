// M30 idioma, tramo 17: registro de auditoría, invitaciones y detalle de
// cuenta (ADR-0045).

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/ui/strings/app_catalog.dart';
import 'package:melora_client/ui/strings/app_strings.dart';
import 'package:melora_client/ui/strings/spanish.dart';

void main() {
  tearDown(() {
    AppCatalog.activate(AppLocale.english);
    AppCatalog.replaceSpanish(spanishTable);
  });

  test('registro de auditoría, en español', () {
    AppCatalog.activate(AppLocale.spanish);

    expect(AppStrings.auditTitle, 'Registro de auditoría');
    expect(AppStrings.auditFilterSignIns, 'Accesos');
    expect(AppStrings.auditColumnEvent, 'Evento');
    expect(AppStrings.auditMonths[0], 'ene');
    expect(AppStrings.auditMonths[11], 'dic');
    expect(AppStrings.auditPseudonymized('u-42'), 'u-42 (seudonimizado)');
    expect(
      AppStrings.auditDisabled('joel', 'luis'),
      'joel desactivó la cuenta luis',
    );
    expect(
      AppStrings.auditRoleChanged('joel', 'luis', 'Admin', 'Oyente'),
      'joel cambió el rol de luis de Admin a Oyente',
    );
    expect(
      AppStrings.auditRoleChanged('joel', 'luis', null, null),
      'joel cambió el rol de luis',
    );
    expect(
      AppStrings.auditPermissionsChanged('joel', 'luis', 2, 1),
      'joel cambió los permisos de luis (quitados: 2, restaurados: 1)',
    );
    expect(
      AppStrings.auditChangedOwn('luis', AppStrings.auditOwnAvatar),
      'luis cambió su foto de perfil',
    );
    expect(AppStrings.auditCreated('joel', null), 'joel creó una cuenta');
    expect(AppStrings.auditSessionsRevoked('luis', 3), 'luis cerró 3 sesiones');
    expect(AppStrings.auditSessionsRevoked('luis', 1), 'luis cerró 1 sesión');
    expect(
      AppStrings.auditInviteCreated('joel', 'listener'),
      'joel creó una invitación de Oyente',
    );
    expect(
      AppStrings.auditInviteRevoked('joel', 'admin', 'failed_attempts'),
      'Se revocó una invitación de Admin tras demasiados intentos fallidos',
    );
    expect(
      AppStrings.auditInviteRevoked('joel', null, null),
      'joel revocó una invitación',
    );
    expect(
      AppStrings.auditSubtitle('Hoy, 10:42', 'joel', 'luis'),
      'Hoy, 10:42 · autor joel · objetivo luis',
    );
    expect(AppStrings.auditGeneric('joel', 'x.y'), 'joel · x.y');
  });

  test('detalle de cuenta y transferencia, en español', () {
    AppCatalog.activate(AppLocale.spanish);

    expect(AppStrings.adminUserAccountActive, 'Cuenta activa');
    expect(AppStrings.adminUserDelete, 'Eliminar usuario…');
    expect(AppStrings.deleteUserTitle('luis'), '¿Eliminar a luis?');
    expect(AppStrings.makeOwnerTitle('luis'), '¿Hacer propietario a luis?');
    expect(AppStrings.adminUserJoined('4 nov 2026'), 'se unió el 4 nov 2026');
    expect(
      AppStrings.resetLinkLead('luis', const Duration(hours: 24)),
      'Un solo uso. Caduca en 24 horas. Envíaselo a luis por un canal en el '
      'que confíes.',
    );
    expect(
      AppStrings.resetLinkLead('luis', const Duration(hours: 72)),
      'Un solo uso. Caduca en 3 días. Envíaselo a luis por un canal en el '
      'que confíes.',
    );
    expect(
      AppStrings.resetLinkNote('luis'),
      'Cuando luis use este enlace, se cerrará su sesión en todos los '
      'dispositivos. Este enlace solo se muestra una vez.',
    );
  });

  test('el inglés sale idéntico en lo recompuesto', () {
    expect(
      AppStrings.auditPermissionsChanged('joel', 'luis', 2, 1),
      'joel changed the permissions of luis (2 removed, 1 restored)',
    );
    expect(
      AppStrings.auditRoleChanged('joel', 'luis', 'Admin', 'User'),
      'joel changed the role of luis from Admin to User',
    );
    expect(
      AppStrings.auditInviteRevoked('joel', 'listener', 'failed_attempts'),
      'A User invite was revoked after too many failed attempts',
    );
    expect(
      AppStrings.auditInviteRevoked('joel', 'admin', 'issuer_lost_authority'),
      'joel revoked an Admin invite when its creator lost access',
    );
    expect(
      AppStrings.auditChangedOwn('luis', AppStrings.auditOwnDisplayName),
      'luis changed their display name',
    );
    expect(AppStrings.auditMonths[10], 'Nov');
    expect(
      AppStrings.auditSubtitle('Today, 10:42', 'joel', null),
      'Today, 10:42 · actor joel',
    );
    expect(
      AppStrings.resetLinkLead('luis', const Duration(hours: 1)),
      'Single use. It expires in 1 hour. Send it to luis over a channel you '
      'trust.',
    );
    expect(
      AppStrings.resetLinkNote('luis'),
      "When luis uses this link, they'll be signed out of every device. "
      'This link is shown only once.',
    );
    expect(AppStrings.deleteUserTitle('luis'), 'Delete luis?');
  });
}
