// M30 idioma, tramo 3: Búsqueda, Biblioteca y sus índices (ADR-0045).

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/ui/strings/app_catalog.dart';
import 'package:melora_client/ui/strings/app_strings.dart';
import 'package:melora_client/ui/strings/spanish.dart';

void main() {
  tearDown(() {
    AppCatalog.activate(AppLocale.english);
    AppCatalog.replaceSpanish(spanishTable);
  });

  test('con el español activo, Búsqueda y Biblioteca devuelven español', () {
    AppCatalog.activate(AppLocale.spanish);

    expect(AppStrings.searchHint, 'Canciones, artistas, álbumes');
    expect(AppStrings.searchRecent, 'Búsquedas recientes');
    expect(
      AppStrings.searchRecentRemove('AC/DC'),
      'Quitar «AC/DC» de las búsquedas recientes',
    );
    expect(AppStrings.searchResultsFor('AC/DC'), 'Resultados para “AC/DC”');
    expect(AppStrings.searchNotOnYourServerYet, 'Aún no está en tu servidor');
    expect(AppStrings.libraryTitle, 'Tu biblioteca');
    expect(AppStrings.libraryLikedSongs, 'Favoritos');
    expect(AppStrings.libraryRecentlyAdded, 'Añadido hace poco');
    expect(AppStrings.libraryArtistCount(1), '1 artista');
    expect(AppStrings.libraryArtistCount(4), '4 artistas');
    expect(AppStrings.libraryPlaylistCount(4), '4 playlists');
    expect(AppStrings.sortByArtist, 'Por artista');
    expect(AppStrings.albumsEmpty, 'Aún no tienes álbumes guardados');
  });

  test('con el inglés activo, Búsqueda y Biblioteca devuelven inglés', () {
    AppCatalog.activate(AppLocale.english);

    expect(AppStrings.searchHint, 'Songs, artists, albums');
    expect(
      AppStrings.searchRecentRemove('AC/DC'),
      'Remove "AC/DC" from recent searches',
    );
    expect(AppStrings.searchResultsFor('AC/DC'), 'Results for “AC/DC”');
    expect(AppStrings.libraryTitle, 'Your library');
    expect(AppStrings.libraryArtistCount(1), '1 artist');
    expect(AppStrings.libraryArtistCount(4), '4 artists');
    expect(AppStrings.sortByArtist, 'By artist');
  });
}
