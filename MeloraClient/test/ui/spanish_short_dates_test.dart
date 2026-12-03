import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/features/admin/admin_audit_view.dart';
import 'package:melora_client/ui/strings/app_catalog.dart';
import 'package:melora_client/ui/strings/app_strings.dart';
import 'package:melora_client/ui/strings/spanish.dart';

void main() {
  tearDown(() {
    AppCatalog.activate(AppLocale.english);
    AppCatalog.replaceSpanish(spanishTable);
  });

  // Fechas locales (sin zona) para que `toLocal()` no cambie el día.
  final DateTime nov4 = DateTime(2026, 11, 4, 18, 12);
  final DateTime now = DateTime(2026, 11, 7, 12);

  test('shortDayMonth en inglés', () {
    expect(AppStrings.shortDayMonth(nov4), 'Nov 4');
    expect(AppStrings.shortDayMonth(nov4, withYear: true), 'Nov 4, 2026');
  });

  test('shortDayMonth en español: día antes que mes, mes en minúscula', () {
    AppCatalog.activate(AppLocale.spanish);
    expect(AppStrings.shortDayMonth(nov4), '4 nov');
    expect(AppStrings.shortDayMonth(nov4, withYear: true), '4 nov 2026');
    expect(AppStrings.shortMonth(DateTime(2026, 1, 9)), 'ene');
  });

  test('auditWhen en inglés no cambia', () {
    expect(auditWhen(DateTime(2026, 11, 7, 10, 42), now), 'Today, 10:42');
    expect(auditWhen(DateTime(2026, 11, 6, 21, 3), now), 'Yesterday, 21:03');
    expect(auditWhen(nov4, now), 'Nov 4, 18:12');
    expect(auditWhen(DateTime(2025, 11, 4, 8, 5), now), 'Nov 4, 2025, 08:05');
  });

  test('auditWhen en español', () {
    AppCatalog.activate(AppLocale.spanish);
    expect(auditWhen(DateTime(2026, 11, 7, 10, 42), now), 'Hoy, 10:42');
    expect(auditWhen(DateTime(2026, 11, 6, 21, 3), now), 'Ayer, 21:03');
    expect(auditWhen(nov4, now), '4 nov, 18:12');
    expect(auditWhen(DateTime(2025, 11, 4, 8, 5), now), '4 nov 2025, 08:05');
  });

  test('adminInviteCreatedAt en los dos idiomas', () {
    expect(AppStrings.adminInviteCreatedAt(nov4), 'Nov 4, 18:12');
    AppCatalog.activate(AppLocale.spanish);
    expect(AppStrings.adminInviteCreatedAt(nov4), '4 nov, 18:12');
  });
}
