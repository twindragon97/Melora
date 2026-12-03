// M30 idioma: singulares que salían en plural en español, anuncio de la sesión
// privada con el género correcto y nombre de proveedor dentro del catálogo.

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/ui/strings/app_catalog.dart';
import 'package:melora_client/ui/strings/app_strings.dart';
import 'package:melora_client/ui/strings/spanish.dart';

void main() {
  tearDown(() {
    AppCatalog.activate(AppLocale.english);
    AppCatalog.replaceSpanish(spanishTable);
  });

  test('singular y plural en español', () {
    AppCatalog.activate(AppLocale.spanish);

    expect(AppStrings.playlistPendingCount(1), '1 pendiente');
    expect(AppStrings.playlistPendingCount(3), '3 pendientes');
    expect(AppStrings.lastFmDiscarded(1), '1 descartado');
    expect(AppStrings.lastFmDiscarded(3), '3 descartados');
    expect(AppStrings.lastFmLovedNotAdded(1), '1 no se pudo añadir');
    expect(AppStrings.lastFmLovedNotAdded(3), '3 no se pudieron añadir');
  });

  test('singular y plural en inglés, como siempre', () {
    AppCatalog.activate(AppLocale.english);

    expect(AppStrings.playlistPendingCount(1), '1 pending');
    expect(AppStrings.playlistPendingCount(3), '3 pending');
    expect(AppStrings.lastFmDiscarded(1), '1 discarded');
    expect(AppStrings.lastFmDiscarded(3), '3 discarded');
    expect(AppStrings.lastFmLovedNotAdded(1), "1 couldn't be added");
    expect(AppStrings.lastFmLovedNotAdded(3), "3 couldn't be added");
  });

  test('anuncio de la sesión privada, en los dos idiomas', () {
    AppCatalog.activate(AppLocale.spanish);
    expect(
      AppStrings.privacyPrivateSessionAnnouncement(isOn: true),
      'Sesión privada, activada',
    );
    expect(
      AppStrings.privacyPrivateSessionAnnouncement(isOn: false),
      'Sesión privada, desactivada',
    );

    AppCatalog.activate(AppLocale.english);
    expect(AppStrings.privacyPrivateSession, 'Private session');
    expect(
      AppStrings.privacyPrivateSessionAnnouncement(isOn: true),
      'Private session, on',
    );
    expect(
      AppStrings.privacyPrivateSessionAnnouncement(isOn: false),
      'Private session, off',
    );
  });

  test('nombre del proveedor de importación, en los dos idiomas', () {
    AppCatalog.activate(AppLocale.spanish);
    expect(AppStrings.providersSpotifyImportName, 'Importación de Spotify');
    AppCatalog.activate(AppLocale.english);
    expect(AppStrings.providersSpotifyImportName, 'Spotify import');
  });
}
