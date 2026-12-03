// M30 idioma, tramo 21: ajustes del servidor y botón «Test» de la
// administración (ADR-0045).

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/state/admin_providers_provider.dart';
import 'package:melora_client/ui/strings/app_catalog.dart';
import 'package:melora_client/ui/strings/app_strings.dart';
import 'package:melora_client/ui/strings/spanish.dart';

void main() {
  tearDown(() {
    AppCatalog.activate(AppLocale.english);
    AppCatalog.replaceSpanish(spanishTable);
  });

  test('ajustes del servidor y Test, en español', () {
    AppCatalog.activate(AppLocale.spanish);

    expect(AppStrings.settingsTitle, 'Ajustes del servidor');
    expect(AppStrings.settingsServerGroup, 'Servidor');
    expect(AppStrings.settingsChange, 'Cambiar');
    expect(AppStrings.settingsDays(1), '1 día');
    expect(AppStrings.settingsDays(180), '180 días');
    expect(
      AppStrings.settingsJournalAttention(3, null),
      'Necesita atención: 3 líneas pendientes',
    );
    expect(
      AppStrings.settingsJournalAttention(3, '5 min'),
      'Necesita atención: 3 líneas pendientes, la más antigua 5 min',
    );
    expect(
      AppStrings.retentionChanged(365),
      'La conservación del registro de auditoría ahora es de 365 días.',
    );
    expect(
      AppStrings.storageCacheShare(1024 * 1024, 50 * 1024 * 1024),
      '1 MB de 50 MB',
    );
    expect(
      AppStrings.storageMeasuredAgo(const Duration(hours: 2)),
      'Medido hace 2 h',
    );
    expect(AppStrings.providersTest, 'Probar');
    expect(AppStrings.providerChipLabel(ProviderChip.working), 'Funciona');
    expect(AppStrings.providersNeedAttention(2), '⚠ 2 necesitan atención');
    expect(AppStrings.providerAgo(const Duration(minutes: 5)), 'hace 5 min');
    expect(AppStrings.providersTestWorking(120), '✓ Funciona · 120 ms');
    expect(
      AppStrings.providersTestUnreachable(isDesktop: true),
      '⚠ No se pudo conectar con Melora',
    );
    expect(AppStrings.providersTestAgainMobile(75), 'Vuelve a probar en 1:15');
    expect(
      AppStrings.providerTestFailedReason('timeout', 'Spotify'),
      'Spotify no respondió a tiempo',
    );
    expect(
      AppStrings.providerTestNotRunReason('stopped', 'YouTube'),
      'YouTube está detenido en este servidor',
    );
    expect(AppStrings.adminInvitationExpired, 'Caducada');
  });

  test('en inglés lo recompuesto sale idéntico', () {
    AppCatalog.activate(AppLocale.english);

    expect(AppStrings.settingsDays(1), '1 day');
    expect(AppStrings.settingsDays(180), '180 days');
    expect(
      AppStrings.settingsJournalAttention(3, '5 min'),
      'Needs attention: 3 lines pending, oldest 5 min',
    );
    expect(AppStrings.settingsEntrySub(365), 'Audit log kept 365 days');
    expect(AppStrings.retentionChanged(1), 'Audit log retention is now 1 day.');
    expect(
      AppStrings.storageCacheShare(1024 * 1024, 50 * 1024 * 1024),
      '1 MB of 50 MB',
    );
    expect(
      AppStrings.storageMeasuredAgo(const Duration(minutes: 7)),
      'Measured 7 min ago',
    );
    expect(AppStrings.providersNeedAttention(2), '⚠ 2 need attention');
    expect(
      AppStrings.providersLastProblem('x', 'just now'),
      'Last problem: x · just now',
    );
    expect(AppStrings.providersTestWorking(120), '✓ Working · 120 ms');
    expect(
      AppStrings.providersTestForbidden(isDesktop: false),
      "✕ Your account can't run tests",
    );
    expect(AppStrings.providersTestAgainMobile(75), 'Test again in 1:15');
    expect(AppStrings.providersTestAgainDesktop(9), 'Test again in 9 s');
    expect(
      AppStrings.providerTestFailedReason('rate_limited', 'Spotify'),
      'Spotify rate limit',
    );
    expect(
      AppStrings.providerTestNotRunReason('x', 'Last.fm'),
      'Last.fm is not available right now',
    );
    expect(AppStrings.providerAgo(const Duration(days: 3)), '3 days ago');
  });
}
