// M30 idioma, tramo 4: Álbum, Artista y Lista (ADR-0045).

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/ui/strings/app_catalog.dart';
import 'package:melora_client/ui/strings/app_strings.dart';
import 'package:melora_client/ui/strings/spanish.dart';

void main() {
  tearDown(() {
    AppCatalog.activate(AppLocale.english);
    AppCatalog.replaceSpanish(spanishTable);
  });

  test('con el español activo, Álbum, Artista y Lista devuelven español', () {
    AppCatalog.activate(AppLocale.spanish);

    // Álbum.
    expect(AppStrings.albumShuffle, 'Aleatorio');
    expect(AppStrings.albumDownloadAll, 'Descargar todo');
    expect(AppStrings.albumEmpty, 'Este álbum no tiene pistas');
    expect(AppStrings.importFinishedToast(''), 'Importación terminada');
    expect(
      AppStrings.importFinishedToast('Rock'),
      'Importación terminada · Rock',
    );
    expect(
      AppStrings.importHeaderFinding(3, 10),
      'Buscando canciones · 3 de 10',
    );
    expect(AppStrings.artistAlbumCount(1), '1 álbum');
    expect(AppStrings.artistAlbumCount(4), '4 álbumes');
    expect(AppStrings.mixMadeFor('Joel'), 'Hecho para Joel');
    // Artista.
    expect(AppStrings.artistFollow, 'Seguir');
    expect(AppStrings.artistDiscography, 'Discografía');
    // El separador de miles también cambia de idioma: punto en español, como
    // lo escribe el diseño del owner («12.480»). Es el único sitio que agrupa
    // MILES; los DECIMALES de otros sitios siguen con punto y son trabajo
    // pendiente (`m30-appearance.md` §6.4).
    expect(
      AppStrings.monthlyListenersLabel(1234567),
      '1.234.567 oyentes al mes',
    );
    // Lista.
    expect(AppStrings.playlistEdit, 'Editar');
    expect(AppStrings.mixSaveOpen, 'Abrir');
    expect(
      AppStrings.playlistLoadFailed,
      'No se pudo cargar esta playlist. Inténtalo de nuevo',
    );
    expect(
      AppStrings.mixSaveLimitReached,
      'Has llegado al límite de playlists',
    );
  });

  test('con el inglés activo, Álbum, Artista y Lista devuelven inglés', () {
    AppCatalog.activate(AppLocale.english);

    expect(AppStrings.albumShuffle, 'Shuffle');
    expect(AppStrings.importFinishedToast('Rock'), 'Import finished · Rock');
    expect(AppStrings.importHeaderFinding(3, 10), 'Finding songs · 3 of 10');
    expect(AppStrings.artistAlbumCount(4), '4 albums');
    expect(AppStrings.artistFollow, 'Follow');
    expect(
      AppStrings.monthlyListenersLabel(1234567),
      '1,234,567 monthly listeners',
    );
    expect(AppStrings.playlistEdit, 'Edit');
    expect(AppStrings.mixSaveOpen, 'Open');
  });
}
