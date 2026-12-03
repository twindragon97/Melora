// M30 idioma, tramo 15: comparar y confirmar la fusión (ADR-0045).

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/ui/strings/app_catalog.dart';
import 'package:melora_client/ui/strings/app_strings.dart';
import 'package:melora_client/ui/strings/spanish.dart';

void main() {
  tearDown(() {
    AppCatalog.activate(AppLocale.english);
    AppCatalog.replaceSpanish(spanishTable);
  });

  test('comparar pistas, en español', () {
    AppCatalog.activate(AppLocale.spanish);

    expect(AppStrings.mergeCompareTitle, 'Comparar');
    expect(AppStrings.mergeKeeps, 'Se queda');
    expect(AppStrings.mergeAction, 'Fusionar');
    expect(AppStrings.mergeLength, 'Duración');
    expect(AppStrings.mergeAudioNone, 'Sin audio');
    expect(
      AppStrings.mergeDurationDiffers('0:12'),
      'La duración difiere en 0:12.',
    );
    expect(AppStrings.mergeLoadFailedBody, ' No se ha cambiado nada.');
  });

  test('comparar artistas, en español', () {
    AppCatalog.activate(AppLocale.spanish);

    expect(AppStrings.mergeArtistCounts(1, 1), '1 pista · 1 álbum');
    expect(AppStrings.mergeArtistCounts(7, 3), '7 pistas · 3 álbumes');
    expect(
      AppStrings.mergeArtistSideSummary(
        hasMusicBrainz: true,
        hasYoutube: false,
        tracks: 4,
      ),
      'enlace de MusicBrainz, 4 pistas',
    );
    expect(
      AppStrings.mergeArtistSideSummary(
        hasMusicBrainz: false,
        hasYoutube: false,
        tracks: 1,
      ),
      'sin enlaces, 1 pista',
    );
    expect(AppStrings.mergeArtistDoneToast('Queen'), 'Fusionado en «Queen»');
  });

  test('confirmar y errores, en español', () {
    AppCatalog.activate(AppLocale.spanish);

    expect(AppStrings.mergeSheetTitle, '¿Fusionar estas pistas?');
    expect(AppStrings.mergeDoneToast('Intro'), 'Fusionado en Intro');
    expect(AppStrings.mergeToastUndo, 'Deshacer');
    expect(AppStrings.mergeToastUndone, 'Fusión deshecha');
    expect(AppStrings.mergeBusyBody, ' Inténtalo de nuevo en un momento.');
  });

  test('el inglés visible no cambia', () {
    AppCatalog.activate(AppLocale.english);

    expect(AppStrings.mergeCompareTitle, 'Compare');
    expect(AppStrings.mergeDurationDiffers('0:12'), 'Length differs by 0:12.');
    expect(AppStrings.mergeArtistCounts(1, 2), '1 track · 2 albums');
    expect(AppStrings.mergeArtistCounts(3, 1), '3 tracks · 1 album');
    expect(
      AppStrings.mergeArtistSideSummary(
        hasMusicBrainz: true,
        hasYoutube: true,
        tracks: 2,
      ),
      'MusicBrainz and YouTube Music links, 2 tracks',
    );
    expect(AppStrings.mergeArtistDoneToast('Queen'), 'Merged into «Queen»');
    expect(AppStrings.mergeDoneToast('Intro'), 'Merged into Intro');
  });
}
