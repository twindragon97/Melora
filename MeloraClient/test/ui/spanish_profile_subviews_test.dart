// M30 idioma, tramo 10: subvistas de perfil y reautenticación (ADR-0045).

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

    expect(AppStrings.editProfileDisplayName, 'Nombre visible');
    expect(AppStrings.editProfileChange, 'Cambiar');
    expect(AppStrings.accountSignIn, 'Acceso');
    expect(AppStrings.accountTwoFactor, 'Verificación en dos pasos');
    expect(AppStrings.accountChangePassword, 'Cambiar contraseña');
    expect(AppStrings.accountEditPill, 'Editar');
    expect(AppStrings.accountComingSoon, 'Próximamente');
    expect(AppStrings.changePasswordSaving, 'Guardando…');
    expect(AppStrings.reauthContinue, 'Continuar');
    expect(AppStrings.reauthTitle, 'Confirma que eres tú');
  });

  test('la función con marcador se rellena en español', () {
    AppCatalog.activate(AppLocale.spanish);

    expect(
      AppStrings.reauthRateLimited(30),
      'Demasiados intentos. Inténtalo de nuevo en 30 s.',
    );
  });

  test('en inglés la cadena recompuesta sale idéntica', () {
    expect(
      AppStrings.reauthRateLimited(30),
      'Too many attempts. Try again in 30 s.',
    );
    expect(AppStrings.accountSignIn, 'Sign-in');
    expect(AppStrings.reauthWrongPassword, "That password isn't right.");
  });
}
