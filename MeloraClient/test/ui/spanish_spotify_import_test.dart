// M30 idioma, tramo 8: Importar de Spotify (ADR-0045).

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

    expect(AppStrings.spotifyImportTitle, 'Importar de Spotify');
    expect(AppStrings.spotifyImportUrlLabel, 'Enlace de Spotify');
    expect(AppStrings.spotifyImportUrlHint, 'open.spotify.com/playlist/…');
    expect(AppStrings.spotifyImportTryAgain, 'Reintentar');
    expect(AppStrings.spotifyImportConfirm, 'Importar playlist');
    expect(AppStrings.spotifyImportByOwner, 'de');
    expect(AppStrings.spotifyImportAlbumSaved, 'Guardado en tu biblioteca');
    expect(
      AppStrings.spotifyImportTooManyRequests,
      'Demasiadas peticiones. Espera un momento e inténtalo de nuevo.',
    );
    expect(
      AppStrings.spotifyImportLead,
      'Melora copia la playlist en tu biblioteca y descarga las canciones '
      'que aún no están en tu servidor. Es una copia única, no una '
      'sincronización.',
    );
  });

  test('las funciones con marcador y recuento se rellenan en español', () {
    AppCatalog.activate(AppLocale.spanish);

    expect(
      AppStrings.spotifyImportFindingSongs(3, 10),
      'Buscando canciones · 3 de 10',
    );
    expect(AppStrings.spotifyImportReviewPicks(1), 'Revisar 1 elección');
    expect(AppStrings.spotifyImportReviewPicks(4), 'Revisar 4 elecciones');
    expect(
      AppStrings.spotifyImportSkippedCounts(1, 0),
      'Quedará fuera, como mínimo, 1 archivo local.',
    );
    expect(
      AppStrings.spotifyImportSkippedCounts(0, 3),
      'Quedarán fuera, como mínimo, 3 episodios.',
    );
    expect(
      AppStrings.spotifyImportSkippedCounts(1, 1),
      'Quedarán fuera, como mínimo, 1 archivo local y 1 episodio.',
    );
    expect(
      AppStrings.spotifyImportSkippedCounts(2, 5),
      'Quedarán fuera, como mínimo, 2 archivos locales y 5 episodios.',
    );
  });

  test('los rótulos bajo un recuento van en plural, y el estado no cambia', () {
    AppCatalog.activate(AppLocale.spanish);

    expect(AppStrings.spotifyImportFound, 'Encontradas');
    expect(AppStrings.spotifyImportDownloaded, 'Descargadas');
    expect(AppStrings.spotifyImportAlreadyPresent, 'Ya en tu servidor');
    expect(AppStrings.spotifyImportPending, 'Pendientes');
    expect(AppStrings.spotifyImportNeedsPick, 'Por elegir');
    expect(AppStrings.spotifyImportNotFound, 'Sin encontrar');
    expect(AppStrings.spotifyImportFailed, 'Fallidas');
    // Sin contexto sigue siendo el estado de fila, en singular.
    expect(AppCatalog.of('Failed'), 'Falló');
    expect(AppCatalog.of('Needs your pick'), 'Elige una versión');
    expect(AppCatalog.of('Not found'), 'No se encontró');
  });

  test('en inglés los rótulos de recuento son el inglés pelado', () {
    AppCatalog.activate(AppLocale.english);

    expect(AppStrings.spotifyImportFound, 'Found');
    expect(AppStrings.spotifyImportDownloaded, 'Downloaded');
    expect(AppStrings.spotifyImportAlreadyPresent, 'Already on your server');
    expect(AppStrings.spotifyImportPending, 'Pending');
    expect(AppStrings.spotifyImportNeedsPick, 'Needs your pick');
    expect(AppStrings.spotifyImportNotFound, 'Not found');
    expect(AppStrings.spotifyImportFailed, 'Failed');
    expect(AppCatalog.of('Failed', context: 'count'), 'Failed');
  });

  test('en inglés el texto visible no cambia', () {
    AppCatalog.activate(AppLocale.english);

    expect(AppStrings.spotifyImportTitle, 'Import from Spotify');
    expect(
      AppStrings.spotifyImportFindingSongs(3, 10),
      'Finding songs · 3 of 10',
    );
    expect(AppStrings.spotifyImportReviewPicks(1), 'Review 1 pick');
    expect(AppStrings.spotifyImportReviewPicks(4), 'Review 4 picks');
    expect(
      AppStrings.spotifyImportSkippedCounts(1, 0),
      'At least 1 local file will be left out.',
    );
    expect(
      AppStrings.spotifyImportSkippedCounts(0, 3),
      'At least 3 episodes will be left out.',
    );
    expect(
      AppStrings.spotifyImportSkippedCounts(1, 1),
      'At least 1 local file and 1 episode will be left out.',
    );
    expect(
      AppStrings.spotifyImportSkippedCounts(2, 5),
      'At least 2 local files and 5 episodes will be left out.',
    );
  });
}
