// M30 idioma, tramo 5: Favoritos, Historial y Crear/Editar lista (ADR-0045).

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/ui/strings/app_catalog.dart';
import 'package:melora_client/ui/strings/app_strings.dart';
import 'package:melora_client/ui/strings/spanish.dart';

void main() {
  tearDown(() {
    AppCatalog.activate(AppLocale.english);
    AppCatalog.replaceSpanish(spanishTable);
  });

  // 5 de octubre de 2026 es lunes; 1 de diciembre de 2026, martes.
  final DateTime monday = DateTime(2026, 10, 5);
  final DateTime tuesday = DateTime(2026, 12, 1);

  test('con el español activo, las tres secciones devuelven español', () {
    AppCatalog.activate(AppLocale.spanish);

    expect(AppStrings.likedSongsPrivateBadge, 'Solo tú ves esto');
    expect(AppStrings.likedSongsEmpty, 'Aún no tienes favoritos');
    expect(AppStrings.likedSortTitle, 'Ordenar favoritos');
    expect(AppStrings.likedSortByTitle, 'Título');
    expect(AppStrings.likedSortByArtist, 'Artista');
    expect(AppStrings.historyToday, 'Hoy');
    expect(AppStrings.historyYesterday, 'Ayer');
    expect(AppStrings.historyEarlier, 'Esta semana');
    expect(AppStrings.historyLoadMore, 'Cargar más');
    expect(AppStrings.playlistNameLabel, 'Nombre');
    expect(
      AppStrings.playlistNameTooLong,
      'Los nombres pueden tener hasta 100 caracteres',
    );
    expect(
      AppStrings.playlistDescriptionTooLong,
      'Las descripciones pueden tener hasta 300 caracteres',
    );
    expect(
      AppStrings.playlistDeleteConfirmBody('Rock'),
      '«Rock» se quitará de tu biblioteca. No se puede deshacer.',
    );
    expect(AppStrings.playlistReorderHint, 'Arrastra para reordenar');
    expect(AppStrings.save, 'Guardar');
  });

  test('historyDateLabel en español: día antes que el mes, abreviado', () {
    AppCatalog.activate(AppLocale.spanish);

    expect(AppStrings.historyDateLabel(monday), 'lun, 5 oct');
    expect(AppStrings.historyDateLabel(tuesday), 'mar, 1 dic');
    // La cabecera de mix usa la misma fecha.
    expect(AppStrings.mixUpdated(monday), 'Actualizado lun, 5 oct');
  });

  test('con el inglés activo, las tres secciones devuelven inglés', () {
    AppCatalog.activate(AppLocale.english);

    expect(AppStrings.likedSongsEmpty, 'No liked songs yet');
    expect(AppStrings.historyToday, 'Today');
    expect(AppStrings.historyEarlier, 'Earlier this week');
    expect(
      AppStrings.playlistNameTooLong,
      'Names can be up to 100 characters',
    );
    expect(
      AppStrings.playlistDeleteConfirmBody('Rock'),
      '“Rock” will be removed from your library. This cannot be undone.',
    );
    expect(AppStrings.historyDateLabel(monday), 'Mon, Oct 5');
    expect(AppStrings.historyDateLabel(tuesday), 'Tue, Dec 1');
    expect(AppStrings.mixUpdated(monday), 'Updated Mon, Oct 5');
  });
}
