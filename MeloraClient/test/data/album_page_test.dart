// Parser de `GET /api/v1/albums/{ref}` (unified-album-view.md §2.3-§2.4).

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/album_page.dart';
import 'package:melora_client/data/api/search_responses.dart';

import '../support/album_page_json.dart';

void main() {
  _headerContractTests();
  test('filas mixtas: la clave track decide el tipo, una sola lista', () {
    final AlbumPage page = AlbumPage.fromJson(
      albumPageJson(
        source: 'youtube_music',
        canonicalRef: 'ytm:MPREb_x',
        albumId: null,
        browseId: 'MPREb_x',
        items: <Map<String, dynamic>>[
          albumPageCatalogRow(),
          albumPageProviderRow(),
        ],
      ),
    );

    expect(page.items[0], isA<ExternalPageTrackOnServer>());
    expect(page.items[1], isA<ExternalPageTrackFromProvider>());
    expect(page.source, AlbumPageSource.youtubeMusic);
    expect(page.album?.albumId, isNull);
    expect(page.album?.browseId, 'MPREb_x');
    expect(page.version, 586);
  });

  test('copia: id y browse_id, canónica ytm, todas las filas del catálogo', () {
    final AlbumPage page = AlbumPage.fromJson(
      albumPageJson(
        source: 'copy',
        canonicalRef: 'ytm:MPREb_x',
        albumId: 'uuid-1',
        browseId: 'MPREb_x',
      ),
    );

    expect(page.album?.canonicalRef, 'ytm:MPREb_x');
    expect(page.album?.albumId, 'uuid-1');
    expect(page.source, AlbumPageSource.copy);
    expect(page.items.single, isA<ExternalPageTrackOnServer>());
    expect(page.canSaveAlbum, isTrue);
    expect(page.supportsBulkDownload, isTrue);
  });

  test('álbum sólo del servidor: sin browse_id y con resumen del servidor', () {
    final AlbumPage page = AlbumPage.fromJson(
      albumPageJson(downloadSummary: downloadSummaryJson(total: 9)),
    );

    expect(page.source, AlbumPageSource.catalog);
    expect(page.album?.browseId, isNull);
    expect(page.album?.artistNames, 'AC/DC');
    expect(page.downloadSummary?.total, 9);
  });

  test('en vivo y sin opcionales: no rompe', () {
    final Map<String, dynamic> json = albumPageJson(
      source: 'youtube_music',
      canonicalRef: 'ytm:MPREb_x',
      albumId: null,
      browseId: 'MPREb_x',
    );
    json
      ..remove('active_bulk')
      ..remove('download_summary')
      ..remove('version')
      ..remove('available_actions')
      ..remove('user_state');
    (json['album'] as Map<String, dynamic>)
      ..['artists'] = <dynamic>[]
      ..remove('year');

    final AlbumPage page = AlbumPage.fromJson(json);

    expect(page.downloadSummary, isNull);
    expect(page.activeBulk, isNull);
    expect(page.version, isNull);
    expect(page.canSaveAlbum, isFalse);
    expect(page.isSaved, isFalse);
    expect(page.album?.year, isNull);
    expect(page.album?.artistNames, '');
  });

  test('fuente desconocida cae a unknown; canonical_ref vacía falla', () {
    expect(
      AlbumPage.fromJson(albumPageJson(source: 'tidal')).source,
      AlbumPageSource.unknown,
    );
    expect(
      () => AlbumPage.fromJson(albumPageJson(canonicalRef: ' ')),
      throwsFormatException,
    );
  });

  test('external.status distinto de ok no exige album', () {
    final Map<String, dynamic> json = albumPageJson(
      externalStatus: 'rate_limited',
    )..remove('album');
    final AlbumPage page = AlbumPage.fromJson(json);

    expect(page.externalStatus, ExternalStatus.rateLimited);
    expect(page.album, isNull);
  });

  test('página viva fallida: album null, sin items ni version', () {
    final AlbumPage page = AlbumPage.fromJson(<String, dynamic>{
      'source': 'youtube_music',
      'album': null,
      'items': <dynamic>[],
      'external': <String, dynamic>{'status': 'unavailable'},
    });

    expect(page.album, isNull);
    expect(page.items, isEmpty);
    expect(page.version, isNull);
    expect(page.externalStatus, ExternalStatus.unavailable);
  });

  test('cabecera: fecha, tipo, edición y pistas se leen del contrato', () {
    final Map<String, dynamic> json = albumPageJson();
    (json['album'] as Map<String, dynamic>)
      ..['release_date'] = '2020-05-15'
      ..['release_type'] = 'album'
      ..['edition'] = 'standard';

    final AlbumPage page = AlbumPage.fromJson(json);

    expect(page.album?.releaseDate, '2020-05-15');
    expect(page.album?.releaseType, 'album');
    expect(page.album?.edition, 'standard');
    expect(page.album?.totalTracks, 2);
    expect(page.album?.year, 1990);
    expect(page.album?.title, 'The Razors Edge');
    expect(page.album?.artwork, isNull);
  });

  test('guardado: save_album e is_saved verdadero se leen; sin ellos, no', () {
    final AlbumPage saved = AlbumPage.fromJson(
      albumPageJson(isSaved: true, availableActions: <String>['save_album']),
    );
    expect(saved.canSaveAlbum, isTrue);
    expect(saved.isSaved, isTrue);

    final AlbumPage plain = AlbumPage.fromJson(
      albumPageJson(availableActions: <String>[]),
    );
    expect(plain.canSaveAlbum, isFalse);
    expect(plain.isSaved, isFalse);
  });

  test('acción desconocida o user_state raro: se ignoran sin lanzar', () {
    final Map<String, dynamic> json = albumPageJson(
      availableActions: <String>['follow_artist'],
    )..['user_state'] = 'no soy un objeto';

    final AlbumPage page = AlbumPage.fromJson(json);

    expect(page.canSaveAlbum, isFalse);
    expect(page.isSaved, isFalse);
  });

  group('fallo claro en campos requeridos', () {
    test('falta album, items o external con external ok -> lanza', () {
      expect(
        () => AlbumPage.fromJson(albumPageJson()..remove('album')),
        throwsFormatException,
      );
      expect(
        () => AlbumPage.fromJson(albumPageJson()..remove('items')),
        throwsFormatException,
      );
      expect(
        () => AlbumPage.fromJson(albumPageJson()..remove('external')),
        throwsFormatException,
      );
    });

    test('título de otro tipo -> lanza', () {
      final Map<String, dynamic> json = albumPageJson();
      (json['album'] as Map<String, dynamic>)['title'] = 42;

      expect(() => AlbumPage.fromJson(json), throwsFormatException);
    });

    test('una fila que no es objeto o con track roto -> lanza', () {
      expect(
        () => AlbumPage.fromJson(albumPageJson()..['items'] = <dynamic>['x']),
        throwsFormatException,
      );
      final Map<String, dynamic> row = albumPageCatalogRow();
      (row['track'] as Map<String, dynamic>).remove('id');
      expect(
        () => AlbumPage.fromJson(
          albumPageJson(items: <Map<String, dynamic>>[row]),
        ),
        throwsFormatException,
      );
    });
  });
}

void _headerContractTests() {
  group('cabecera: identidad coherente con la canónica (C-L1)', () {
    test('ytm: sin browse_id -> lanza', () {
      final Map<String, dynamic> json = albumPageJson(
        source: 'youtube_music',
        canonicalRef: 'ytm:MPREb_x',
        albumId: null,
      );
      expect(() => AlbumPage.fromJson(json), throwsFormatException);
    });

    test('UUID sin album_id -> lanza', () {
      final Map<String, dynamic> json = albumPageJson(
        canonicalRef: 'server-uuid-1',
        albumId: null,
      );
      expect(() => AlbumPage.fromJson(json), throwsFormatException);
    });
  });
}
