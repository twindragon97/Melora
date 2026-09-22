// Pruebas de las tarjetas: todas se construyen sin error y pintan lo que el
// prototipo pinta, y `MixCard` pinta la atribución de Last.fm solo cuando
// viene (`D-50`: nunca se inventa).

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

void main() {
  group('las tarjetas se construyen y pintan sus textos', () {
    testWidgets('AlbumCard', (WidgetTester tester) async {
      await tester.pumpWidget(
        _wrap(
          const AlbumCard(
            title: 'Back in Black',
            subtitle: 'AC/DC',
            gradientKey: 'black',
            initials: 'BB',
          ),
        ),
      );
      expect(find.text('Back in Black'), findsOneWidget);
      expect(find.text('AC/DC'), findsOneWidget);
      expect(find.text('BB'), findsOneWidget);
    });

    testWidgets('ArtistCard', (WidgetTester tester) async {
      await tester.pumpWidget(_wrap(const ArtistCard(name: 'AC/DC')));
      expect(find.text('AC/DC'), findsOneWidget);
      expect(
        tester.widget<ArtworkImage>(find.byType(ArtworkImage)).circle,
        isTrue,
      );
    });

    testWidgets('MixCard', (WidgetTester tester) async {
      await tester.pumpWidget(
        _wrap(
          const MixCard(
            badge: 'Daily mix',
            title: 'Riff Engine',
            subtitle: 'Built from your week',
            gradientKey: 'mix',
          ),
        ),
      );
      expect(find.text('DAILY MIX'), findsOneWidget);
      expect(find.text('Riff Engine'), findsOneWidget);
      expect(find.text('Built from your week'), findsOneWidget);
    });

    testWidgets('PlaylistCard en rejilla lleva el título dentro', (
      WidgetTester tester,
    ) async {
      await tester.pumpWidget(
        _wrap(const PlaylistCard(title: 'Gym', gradientKey: 'puppets')),
      );
      expect(find.text('Gym'), findsOneWidget);
    });

    testWidgets('PlaylistCard como fila pinta portada, título y subtítulo', (
      WidgetTester tester,
    ) async {
      await tester.pumpWidget(
        _wrap(
          const PlaylistCard(
            title: 'Gym',
            subtitle: '12 songs',
            gradientKey: 'puppets',
            variant: PlaylistCardVariant.listItem,
          ),
        ),
      );
      expect(find.byType(ArtworkImage), findsOneWidget);
      expect(find.text('Gym'), findsOneWidget);
      expect(find.text('12 songs'), findsOneWidget);
    });

    testWidgets('QuickShortcutCard', (WidgetTester tester) async {
      await tester.pumpWidget(
        _wrap(const QuickShortcutCard(title: 'Liked songs')),
      );
      expect(find.byType(QuickShortcutCard), findsOneWidget);
    });
  });

  group('atribución de Last.fm en MixCard', () {
    testWidgets('se pinta cuando viene', (WidgetTester tester) async {
      await tester.pumpWidget(
        _wrap(
          const MixCard(
            badge: 'Daily mix',
            title: 'Riff Engine',
            subtitle: 'Built from your week',
            gradientKey: 'mix',
            attribution: 'Attribution text',
          ),
        ),
      );
      expect(find.text('Attribution text'), findsOneWidget);
    });

    testWidgets('no pinta nada cuando no viene', (WidgetTester tester) async {
      await tester.pumpWidget(
        _wrap(
          const MixCard(
            badge: 'Daily mix',
            title: 'Riff Engine',
            subtitle: 'Built from your week',
            gradientKey: 'mix',
          ),
        ),
      );
      // Solo la insignia, el título y el subtítulo: ninguna línea vacía de
      // atribución.
      expect(
        find.descendant(of: find.byType(MixCard), matching: find.byType(Text)),
        findsNWidgets(3),
      );
    });
  });
}
