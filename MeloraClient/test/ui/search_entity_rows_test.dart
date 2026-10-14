import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/ui/artwork_image.dart';
import 'package:melora_client/ui/search_entity_rows.dart';

Future<void> _pump(WidgetTester tester, Widget row) {
  return tester.pumpWidget(
    MaterialApp(
      home: Scaffold(
        body: Center(child: SizedBox(width: 400, child: row)),
      ),
    ),
  );
}

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    group('SearchArtistRow ($shell)', () {
      testWidgets('pinta nombre y subtitulo, sin imagen de portada', (
        WidgetTester tester,
      ) async {
        await _pump(
          tester,
          SearchArtistRow(
            name: 'Queen',
            subtitle: 'British band',
            shell: shell,
            onTap: () {},
          ),
        );
        expect(find.text('Queen'), findsOneWidget);
        expect(find.text('British band'), findsOneWidget);
        expect(find.byType(Image), findsNothing);
        final ArtworkImage artwork = tester.widget(find.byType(ArtworkImage));
        expect(artwork.artwork, isNull);
        expect(artwork.circle, isTrue);
      });

      testWidgets('tap llama al callback', (WidgetTester tester) async {
        int taps = 0;
        await _pump(
          tester,
          SearchArtistRow(name: 'Queen', shell: shell, onTap: () => taps++),
        );
        await tester.tap(find.text('Queen'));
        expect(taps, 1);
      });
    });

    group('SearchAlbumRow ($shell)', () {
      testWidgets('pinta titulo y subtitulo, portada cuadrada', (
        WidgetTester tester,
      ) async {
        await _pump(
          tester,
          SearchAlbumRow(
            title: 'The Game',
            subtitle: 'Queen · 1980',
            shell: shell,
            onTap: () {},
          ),
        );
        expect(find.text('The Game'), findsOneWidget);
        expect(find.text('Queen · 1980'), findsOneWidget);
        expect(find.byType(Image), findsNothing);
        final ArtworkImage artwork = tester.widget(find.byType(ArtworkImage));
        expect(artwork.artwork, isNull);
        expect(artwork.circle, isFalse);
      });

      testWidgets('tap llama al callback', (WidgetTester tester) async {
        int taps = 0;
        await _pump(
          tester,
          SearchAlbumRow(title: 'The Game', shell: shell, onTap: () => taps++),
        );
        await tester.tap(find.text('The Game'));
        expect(taps, 1);
      });
    });
  }
}
