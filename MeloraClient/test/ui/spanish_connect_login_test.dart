// M30 idioma, tramo 12: arranque, conectar, entrar e invitación (ADR-0045).

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/ui/strings/app_catalog.dart';
import 'package:melora_client/ui/strings/app_strings.dart';
import 'package:melora_client/ui/strings/spanish.dart';

void main() {
  tearDown(() {
    AppCatalog.activate(AppLocale.english);
    AppCatalog.replaceSpanish(spanishTable);
  });

  test(
    'con el español activo, las pantallas previas al usuario hablan español',
    () {
      AppCatalog.activate(AppLocale.spanish);

      expect(AppStrings.splashTagline, 'Tu música, a tu manera');
      expect(AppStrings.connectTitle, 'Conecta con tu servidor');
      expect(AppStrings.connectServerUrlLabel, 'URL del servidor');
      expect(AppStrings.connectOr, 'o');
      expect(
        AppStrings.connectNetworkError,
        'No se pudo conectar con tu servidor',
      );
      expect(AppStrings.connectConnectButton, 'Conectar');
      expect(AppStrings.connectTryAgainButton, 'Reintentar');
      expect(AppStrings.loginTitle, 'Bienvenido de nuevo');
      expect(AppStrings.loginUsernameLabel, 'Usuario');
      expect(AppStrings.loginPasswordLabel, 'Contraseña');
      expect(AppStrings.loginSubmit, 'Entrar');
      expect(AppStrings.loginShowPassword, 'Ver');
      expect(AppStrings.loginHidePassword, 'Ocultar');
      expect(AppStrings.loginOnline, 'En línea');
      expect(AppStrings.acceptInviteEntry, 'Aceptar invitación');
      expect(AppStrings.acceptInviteCreateAccount, 'Crear cuenta');
      // El rol no administrador es «Oyente», como en su diseño (`listener`).
      expect(AppStrings.acceptInviteRoleUser, 'Oyente');
    },
  );

  test('las cadenas con marcador se rellenan en español', () {
    AppCatalog.activate(AppLocale.spanish);

    expect(AppStrings.acceptInviteJoinTitle('Casa'), 'Unirte a Casa');
    expect(
      AppStrings.acceptInviteInvitedYouAs('Marta', isAdmin: true),
      'Marta te ha invitado como ',
    );
    expect(
      AppStrings.acceptInviteInvitedYouAs('Marta', isAdmin: false),
      'Marta te ha invitado como ',
    );
  });

  test('en inglés el texto visible no cambia', () {
    expect(AppStrings.splashTagline, 'Your music, your way');
    expect(AppStrings.loginSubmit, 'Sign in');
    expect(AppStrings.loginShowPassword, 'Show');
    expect(AppStrings.loginHidePassword, 'Hide');
    expect(AppStrings.acceptInviteJoinTitle('Casa'), 'Join Casa');
    expect(
      AppStrings.acceptInviteInvitedYouAs('Marta', isAdmin: true),
      'Marta invited you as an ',
    );
    expect(
      AppStrings.acceptInviteInvitedYouAs('Marta', isAdmin: false),
      'Marta invited you as a ',
    );
  });
}
