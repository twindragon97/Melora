// Pruebas de las tarjetas del bloque B4b: las cinco se construyen sin
// error, el mosaico de `PlaylistCard` rellena 0-4 carátulas sin dejar
// huecos vacíos, y `MixCard` pinta la atribución de Last.fm solo cuando
// viene.

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/ui/album_card.dart';
import 'package:melora_client/ui/artist_card.dart';
import 'package:melora_client/ui/artwork_image.dart';
import 'package:melora_client/ui/mix_card.dart';
import 'package:melora_client/ui/playlist_card.dart';
import 'package:melora_client/ui/quick_shortcut_card.dart';

Widget _wrap(Widget child) {
  return MaterialApp(
    theme: MeloraTheme.mobile(),
    home: Scaffold(body: Center(child: child)),
  );
}

List<String> _covers(int count) =>
    List<String>.generate(count, (int i) => 'cover-$i');

void main() {
  group('las cinco tarjetas se construyen', () {
    testWidgets('AlbumCard', (WidgetTester tester) async {
      await tester.pumpWidget(
        _wrap(
          const AlbumCard(
            title: 'Back in Black',
            artistName: 'AC/DC',
            artworkId: 'back-in-black',
          ),
        ),
      );
      expect(find.byType(AlbumCard), findsOneWidget);
    });

    testWidgets('ArtistCard', (WidgetTester tester) async {
      await tester.pumpWidget(
        _wrap(const ArtistCard(name: 'AC/DC', artworkId: 'ac-dc')),
      );
      expect(find.byType(ArtistCard), findsOneWidget);
    });

    testWidgets('MixCard', (WidgetTester tester) async {
      await tester.pumpWidget(
        _wrap(const MixCard(title: 'Monday mix', coverArtworkIds: <String>[])),
      );
      expect(find.byType(MixCard), findsOneWidget);
    });

    testWidgets('PlaylistCard', (WidgetTester tester) async {
      await tester.pumpWidget(
        _wrap(const PlaylistCard(title: 'Gym', coverArtworkIds: <String>[])),
      );
      expect(find.byType(PlaylistCard), findsOneWidget);
    });

    testWidgets('QuickShortcutCard', (WidgetTester tester) async {
      await tester.pumpWidget(
        _wrap(const QuickShortcutCard(title: 'Liked songs')),
      );
      expect(find.byType(QuickShortcutCard), findsOneWidget);
    });
  });

  group('mosaico de PlaylistCard', () {
    Future<List<ArtworkImage>> mosaicTiles(
      WidgetTester tester,
      int coverCount,
    ) async {
      await tester.pumpWidget(
        _wrap(PlaylistCard(title: 'Gym', coverArtworkIds: _covers(coverCount))),
      );
      return tester.widgetList<ArtworkImage>(find.byType(ArtworkImage)).toList();
    }

    testWidgets('4 carátulas: 4 tiles, todos con carátula real', (
      WidgetTester tester,
    ) async {
      final List<ArtworkImage> tiles = await mosaicTiles(tester, 4);
      expect(tiles.length, 4);
      expect(tiles.every((ArtworkImage tile) => tile.artworkId != null), isTrue);
    });

    testWidgets('3 carátulas: 4 tiles, 3 reales y 1 de relleno', (
      WidgetTester tester,
    ) async {
      final List<ArtworkImage> tiles = await mosaicTiles(tester, 3);
      final int real = tiles.where((ArtworkImage t) => t.artworkId != null).length;
      expect(tiles.length, 4);
      expect(real, 3);
    });

    testWidgets('2 carátulas: 4 tiles, 2 reales y 2 de relleno', (
      WidgetTester tester,
    ) async {
      final List<ArtworkImage> tiles = await mosaicTiles(tester, 2);
      final int real = tiles.where((ArtworkImage t) => t.artworkId != null).length;
      expect(tiles.length, 4);
      expect(real, 2);
    });

    testWidgets('1 carátula: un único tile a pantalla completa', (
      WidgetTester tester,
    ) async {
      final List<ArtworkImage> tiles = await mosaicTiles(tester, 1);
      expect(tiles.length, 1);
      expect(tiles.single.artworkId, isNotNull);
    });

    testWidgets('0 carátulas: un único tile de respaldo genérico', (
      WidgetTester tester,
    ) async {
      final List<ArtworkImage> tiles = await mosaicTiles(tester, 0);
      expect(tiles.length, 1);
      expect(tiles.single.artworkId, isNull);
    });
  });

  group('atribución de Last.fm en MixCard', () {
    testWidgets('se pinta cuando viene', (WidgetTester tester) async {
      await tester.pumpWidget(
        _wrap(
          const MixCard(
            title: 'Monday mix',
            coverArtworkIds: <String>[],
            attribution: 'Music data and images from Last.fm',
          ),
        ),
      );
      expect(find.text('Music data and images from Last.fm'), findsOneWidget);
    });

    testWidgets('no deja hueco reservado cuando no viene', (
      WidgetTester tester,
    ) async {
      await tester.pumpWidget(
        _wrap(const MixCard(title: 'Monday mix', coverArtworkIds: <String>[])),
      );

      // Sin atribución la columna solo tiene mosaico, separador y título:
      // no hay un cuarto/quinto hueco reservado para una línea vacía.
      final Column column = tester.widget<Column>(
        find
            .descendant(
              of: find.byType(MixCard),
              matching: find.byType(Column),
            )
            .first,
      );
      expect(column.children.length, 3);
    });
  });
}
