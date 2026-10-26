// M27 CWf: sin artwork del servidor, el `artworkId` es null. Nunca el id de la
// pista, del album ni del artista (CW1 los usaba como respaldo).

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/catalog_repository.dart';
import 'package:melora_client/data/api/catalog_result.dart';
import 'package:melora_client/domain/server_artwork.dart';
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/features/catalog/catalog_album_screen.dart';
import 'package:melora_client/state/server_catalog_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/ui/artwork_image.dart';
import 'package:melora_client/ui/track_row.dart';

import '../support/fake_catalog_repository.dart';
import '../support/fake_signed_in_session.dart';

const String _artId = '11111111-2222-3333-4444-555555555555';

class _SessionOnServer extends FakeSignedInSession {}

ServerArtwork _artwork(String id) => ServerArtwork(
  artworkId: id,
  state: ServerArtworkState.pending,
  blurhash: 'LEHV6nWB2yk8pyo0adR*.7kCMdnj',
  urlTemplate: '/api/v1/media/artwork/$id/{profile}?ticket=t',
);

/// Cualquier ArtworkImage que pida una portada al servidor: id no nulo y sin
/// la `Artwork` de la maqueta.
Finder _anyServerCover() => find.byWidgetPredicate(
  (Widget w) => w is ArtworkImage && w.artwork == null && w.artworkId != null,
);

Finder _serverCover(String id) => find.byWidgetPredicate(
  (Widget w) => w is ArtworkImage && w.artwork == null && w.artworkId == id,
);

Future<void> _pumpAlbum(WidgetTester tester, {ServerArtwork? artwork}) async {
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
        sessionControllerProvider.overrideWith(_SessionOnServer.new),
        catalogRepositoryProvider.overrideWithValue(
          FakeCatalogRepository(
            getAlbumHandler:
                ({required String baseUrl, required String albumId}) async =>
                    AlbumDetailSuccess(
                      buildAlbumDetailResponse(id: 'album-1', artwork: artwork),
                    ),
          ),
        ),
      ],
      child: MaterialApp(
        theme: MeloraTheme.mobile(),
        home: const CatalogAlbumScreen(albumId: 'album-1'),
      ),
    ),
  );
  for (int i = 0; i < 10; i++) {
    await tester.pump(const Duration(milliseconds: 100));
  }
}

Future<void> _pumpRow(WidgetTester tester, TrackListItem item) =>
    tester.pumpWidget(
      ProviderScope(
        child: MaterialApp(
          theme: MeloraTheme.mobile(),
          home: Scaffold(body: TrackRow(item: item, isNowPlaying: false)),
        ),
      ),
    );

void main() {
  group('trackListItemFromResponse', () {
    test('sin artwork de pista ni de album el artworkId es null', () {
      final TrackListItem item = trackListItemFromResponse(
        buildAlbumDetailResponse().items.first,
      );

      expect(item.track.id, 'track-1');
      expect(item.track.artworkId, isNull);
    });
  });

  group('fila de pista del servidor', () {
    testWidgets('sin artwork pinta iniciales y no pide ninguna portada', (
      WidgetTester tester,
    ) async {
      final TrackListItem item = trackListItemFromResponse(
        buildAlbumDetailResponse().items.first,
      );

      await _pumpRow(tester, item);

      expect(_anyServerCover(), findsNothing);
      expect(_serverCover('track-1'), findsNothing);
      expect(
        find.descendant(
          of: find.byType(ArtworkImage),
          matching: find.byType(Text),
        ),
        findsOneWidget,
      );
    });

    testWidgets('con artwork sigue pintando ArtworkImage.server con su id', (
      WidgetTester tester,
    ) async {
      final TrackListItem base = trackListItemFromResponse(
        buildAlbumDetailResponse().items.first,
      );
      final TrackListItem item = base.copyWith(
        track: base.track.copyWith(artworkId: _artId),
      );

      await _pumpRow(tester, item);

      expect(_serverCover(_artId), findsOneWidget);
    });
  });

  group('album del servidor', () {
    testWidgets('sin artwork ninguna portada usa el id del album ni de la '
        'pista', (WidgetTester tester) async {
      await _pumpAlbum(tester);

      expect(_anyServerCover(), findsNothing);
      expect(_serverCover('album-1'), findsNothing);
      expect(_serverCover('track-1'), findsNothing);
      expect(find.text('TA'), findsWidgets);
    });

    testWidgets('con artwork la cabecera pinta ArtworkImage.server', (
      WidgetTester tester,
    ) async {
      await _pumpAlbum(tester, artwork: _artwork(_artId));

      expect(_serverCover(_artId), findsWidgets);
      expect(_serverCover('album-1'), findsNothing);
    });
  });
}
