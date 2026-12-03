// M30 idioma, tramo 14: shell de escritorio y listas de duplicados (ADR-0045).

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/ui/strings/app_catalog.dart';
import 'package:melora_client/ui/strings/app_strings.dart';
import 'package:melora_client/ui/strings/spanish.dart';

void main() {
  tearDown(() {
    AppCatalog.activate(AppLocale.english);
    AppCatalog.replaceSpanish(spanishTable);
  });

  test('shell de escritorio, en español', () {
    AppCatalog.activate(AppLocale.spanish);

    expect(AppStrings.desktopBack, 'Atrás (Alt+Izquierda)');
    expect(AppStrings.desktopClearSearch, 'Borrar búsqueda');
    expect(AppStrings.desktopDownloadsChip(3), '3 · descargas');
    expect(AppStrings.desktopSidebarDownloadQueue, 'Cola de descargas');
    expect(AppStrings.desktopFactLength, 'Duración');
    expect(AppStrings.screenTitleEditPlaylist, 'Editar playlist');
    expect(AppStrings.desktopSearchShortcut, 'Ctrl K');
  });

  test('listas de duplicados, en español', () {
    AppCatalog.activate(AppLocale.spanish);

    expect(AppStrings.duplicatesEntrySub(1), '1 posible duplicado');
    expect(AppStrings.duplicatesEntrySub(4), '4 posibles duplicados');
    expect(
      AppStrings.duplicatesSignal(95000),
      'Mismo título · mismo artista · Δ 1:35',
    );
    expect(AppStrings.duplicatesArtistTrackCount(1), '1 pista');
    expect(AppStrings.duplicatesArtistTrackCount(7), '7 pistas');
    expect(
      AppStrings.duplicatesArtistSignal(hasSameName: true, hasSameMbid: true),
      'Mismo nombre · mismo MusicBrainz ID',
    );
    expect(
      AppStrings.duplicatesArtistSignal(hasSameName: false, hasSameMbid: true),
      'Mismo MusicBrainz ID',
    );
    expect(
      AppStrings.duplicatesArtistSignal(hasSameName: false, hasSameMbid: false),
      '',
    );
    expect(AppStrings.duplicatesLoadFailedTitle, 'No se pudo cargar la lista.');
  });

  test('el inglés sale idéntico', () {
    AppCatalog.activate(AppLocale.english);

    expect(AppStrings.desktopDownloadsChip(3), '3 · downloads');
    expect(AppStrings.duplicatesEntrySub(1), '1 possible duplicate');
    expect(AppStrings.duplicatesEntrySub(4), '4 possible duplicates');
    expect(
      AppStrings.duplicatesSignal(95000),
      'Same title · same artist · Δ 1:35',
    );
    expect(AppStrings.duplicatesArtistTrackCount(7), '7 tracks');
    expect(
      AppStrings.duplicatesArtistSignal(hasSameName: true, hasSameMbid: true),
      'Same name · same MusicBrainz ID',
    );
    expect(
      AppStrings.duplicatesArtistSignal(hasSameName: true, hasSameMbid: false),
      'Same name',
    );
    expect(AppStrings.desktopBack, 'Back (Alt+Left)');
  });
}
