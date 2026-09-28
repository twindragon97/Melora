/// `Album.year` anulable: un álbum sin fecha no enseña un año inventado.
///
/// La versión anterior mapeaba un `release_date` ausente a `0` y lo llamaba
/// "hueco explícito". En pantalla no es un hueco: la cabecera del álbum lo
/// pinta como si fuera un año, y D-32 dice que lo que no se sabe no se
/// inventa.
library;

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/domain/album.dart';

Album _album({required String id, required String title, required int? year}) {
  return Album(
    id: id,
    title: title,
    artistId: 'artist-1',
    artistName: 'Artista de Prueba',
    year: year,
    artworkId: 'art-1',
    trackIds: const <String>[],
    isSavedByUser: false,
    kind: AlbumKind.album,
  );
}

void main() {
  group('albumYearLabel', () {
    test('un año conocido se muestra tal cual', () {
      expect(albumYearLabel(_album(id: 'a', title: 'A', year: 1980)), '1980');
    });

    test('sin año la etiqueta queda vacía, no es "0" ni un guion', () {
      expect(albumYearLabel(_album(id: 'a', title: 'A', year: null)), '');
    });
  });

  group('compareAlbumsByYearDesc', () {
    test('ordena de más nuevo a más viejo', () {
      final Album viejo = _album(id: 'v', title: 'Viejo', year: 1975);
      final Album nuevo = _album(id: 'n', title: 'Nuevo', year: 2020);

      expect(compareAlbumsByYearDesc(nuevo, viejo), isNegative);
      expect(compareAlbumsByYearDesc(viejo, nuevo), isPositive);
    });

    test('los desconocidos van al final, no al principio', () {
      // Un álbum sin fecha **no** es el más antiguo. Es el mismo criterio que
      // el `NULLS LAST` de la consulta del servidor, para que las dos listas
      // ordenen igual.
      final Album conAno = _album(id: 'c', title: 'Con año', year: 1975);
      final Album sinAno = _album(id: 's', title: 'Sin año', year: null);

      final List<Album> ordenados = <Album>[sinAno, conAno]
        ..sort(compareAlbumsByYearDesc);

      expect(ordenados.first.id, 'c');
      expect(ordenados.last.id, 's');
    });

    test('dos sin año se ordenan por título, para que el orden sea estable', () {
      final Album b = _album(id: 'b', title: 'Beta', year: null);
      final Album a = _album(id: 'a', title: 'Alfa', year: null);

      final List<Album> ordenados = <Album>[b, a]..sort(compareAlbumsByYearDesc);

      expect(ordenados.map((Album album) => album.title), <String>[
        'Alfa',
        'Beta',
      ]);
    });
  });
}
