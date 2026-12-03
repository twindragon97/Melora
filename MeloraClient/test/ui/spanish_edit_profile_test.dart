// M30 idioma, tramo 11: editar perfil, sesiones, apariencia, avisos,
// privacidad y ayuda (ADR-0045).

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/ui/strings/app_catalog.dart';
import 'package:melora_client/ui/strings/app_strings.dart';
import 'package:melora_client/ui/strings/spanish.dart';

void main() {
  tearDown(() {
    AppCatalog.activate(AppLocale.english);
    AppCatalog.replaceSpanish(spanishTable);
  });

  test('con el español activo, las cadenas fijas devuelven español', () {
    AppCatalog.activate(AppLocale.spanish);

    expect(AppStrings.editProfileTitle, 'Editar perfil');
    expect(AppStrings.editProfileName, 'Nombre visible');
    expect(AppStrings.editProfileSaving, 'Guardando…');
    expect(AppStrings.editProfileRemovePhoto, 'Quitar foto');
    expect(AppStrings.accountSessions, 'Sesiones activas');
    expect(AppStrings.accountCurrent, 'Actual');
    expect(AppStrings.appearanceThemeDark, 'Oscuro');
    expect(AppStrings.appearanceThemeLight, 'Claro');
    expect(
      AppStrings.notificationsServerProblemsSub,
      'Servidor caído o disco lleno',
    );
    expect(AppStrings.helpLicenses, 'Licencias de código abierto');
  });

  test('las cadenas con marcador y las anunciadas se rellenan en español', () {
    AppCatalog.activate(AppLocale.spanish);

    expect(
      AppStrings.privacyPrivateSessionOnSub('18:30'),
      'Termina a las 18:30',
    );
    expect(
      AppStrings.accountSessionWhen(const Duration(minutes: 4)),
      'hace 4 min',
    );
    expect(
      AppStrings.accountSessionWhen(const Duration(days: 3)),
      'hace 3 días',
    );
    expect(AppStrings.accountSessionWhen(const Duration(days: 1)), 'ayer');
    expect(
      AppStrings.accountSessionUnidentifiedSub(const Duration(hours: 2)),
      'No dijo qué era · hace 2 h',
    );
    expect(
      AppStrings.privacyPrivateSessionAnnouncement(isOn: true),
      'Sesión privada, activado',
    );
  });

  test('en inglés las cadenas recompuestas salen idénticas', () {
    expect(AppStrings.privacyPrivateSessionOnSub('18:30'), 'Ends at 18:30');
    expect(
      AppStrings.accountSessionWhen(const Duration(minutes: 4)),
      '4 min ago',
    );
    expect(AppStrings.accountSessionWhen(const Duration(hours: 5)), '5 h ago');
    expect(
      AppStrings.accountSessionWhen(const Duration(days: 3)),
      '3 days ago',
    );
    expect(AppStrings.accountSessionWhen(Duration.zero), 'now');
    expect(
      AppStrings.accountSessionUnidentifiedSub(const Duration(days: 1)),
      "Didn't say what it was · yesterday",
    );
    expect(
      AppStrings.privacyUseHistoryAnnouncement(isOn: false),
      'Use my history for recommendations, off',
    );
  });
}
