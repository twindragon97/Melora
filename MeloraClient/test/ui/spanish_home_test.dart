// M30 A2b-traducción: la tabla española de Home (ADR-0045). La clave es el
// inglés; sin entrada, se ve el inglés y nunca un hueco.

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/ui/strings/app_catalog.dart';
import 'package:melora_client/ui/strings/app_strings.dart';
import 'package:melora_client/ui/strings/spanish.dart';

void main() {
  tearDown(() {
    AppCatalog.activate(AppLocale.english);
    AppCatalog.replaceSpanish(spanishTable);
  });

  test('con el español activo, Home devuelve el español', () {
    AppCatalog.activate(AppLocale.spanish);

    expect(AppStrings.homeRecentlyPlayed, 'Escuchado hace poco');
    expect(AppStrings.homeGreetingTitle('Joel'), 'Cuando quieras, Joel');
    expect(AppStrings.homeBecauseYouPlayed('AC/DC'), 'Porque escuchaste AC/DC');
    expect(AppStrings.playlistTrackCountLabel(1), '1 canción');
    expect(AppStrings.playlistTrackCountLabel(3), '3 canciones');
  });

  test('con el inglés activo, Home devuelve el inglés', () {
    AppCatalog.activate(AppLocale.english);

    expect(AppStrings.homeRecentlyPlayed, 'Recently played');
    expect(AppStrings.homeGreetingTitle('Joel'), 'Ready when you are, Joel');
    expect(AppStrings.playlistTrackCountLabel(3), '3 songs');
  });

  test('una cadena sin entrada en la tabla se ve en inglés, no vacía', () {
    AppCatalog.replaceSpanish(const <String, String>{});
    AppCatalog.activate(AppLocale.spanish);

    expect(AppStrings.homeRecentlyPlayed, 'Recently played');
    expect(AppStrings.homeGreetingTitle('Joel'), 'Ready when you are, Joel');
  });
}
