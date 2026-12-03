// M30 idioma, tramo 9: Perfil (primer trozo) y Ajustes (ADR-0045).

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

    expect(AppStrings.profileEditProfile, 'Editar perfil');
    expect(AppStrings.profileHelp, 'Ayuda y acerca de');
    expect(AppStrings.profileStatTracks, 'pistas');
    expect(AppStrings.profileLastFmNotConnected, 'Desconectado');
    expect(AppStrings.settingsGaplessPlayback, 'Sin pausas');
    expect(AppStrings.settingsPlayback, 'Reproducción');
    expect(AppStrings.settingsSignOut, 'Cerrar sesión');
    expect(AppStrings.devicesCurrentDevice, 'Este dispositivo');
  });

  test('las funciones con marcador se rellenan en español', () {
    AppCatalog.activate(AppLocale.spanish);

    expect(AppStrings.profileServerVersion('1.6.2'), 'Versión 1.6.2');
    expect(AppStrings.serverCardUsedOf('2 TB'), 'usado de 2 TB');
    expect(AppStrings.profileMeta(2026, null), 'Oyente desde 2026');
    expect(AppStrings.profileMeta(2026, 1), 'Oyente desde 2026 · 1 favorito');
    expect(AppStrings.profileMeta(2026, 7), 'Oyente desde 2026 · 7 favoritos');
    expect(
      AppStrings.unsentListensBody(1),
      'Se borrará 1 escucha que aún no se ha enviado.',
    );
    expect(
      AppStrings.unsentListensBody(3),
      'Se borrarán 3 escuchas que aún no se han enviado.',
    );
  });

  test('el aviso del selector de idioma es una sola frase en los dos idiomas', () {
    expect(
      AppStrings.settingsLanguageHint,
      'Auto follows your device language.',
    );

    AppCatalog.activate(AppLocale.spanish);

    expect(
      AppStrings.settingsLanguageHint,
      'Auto sigue el idioma de tu dispositivo.',
    );
  });

  test('en inglés las cadenas recompuestas salen idénticas', () {
    expect(AppStrings.profileServerVersion('1.6.2'), 'Version 1.6.2');
    expect(AppStrings.serverCardUsedOf('2 TB'), 'used of 2 TB');
    expect(AppStrings.profileMeta(2026, null), 'Member since 2026');
    expect(AppStrings.profileMeta(2026, 1), 'Member since 2026 · 1 liked song');
    expect(
      AppStrings.profileMeta(2026, 7),
      'Member since 2026 · 7 liked songs',
    );
    expect(
      AppStrings.unsentListensBody(1),
      '1 listen not sent yet will be deleted.',
    );
    expect(
      AppStrings.unsentListensBody(3),
      '3 listens not sent yet will be deleted.',
    );
    expect(
      AppStrings.accountSignOutAllFailed,
      "Couldn't sign out everywhere. Your other devices are still signed in. "
      'Try again.',
    );
  });
}
