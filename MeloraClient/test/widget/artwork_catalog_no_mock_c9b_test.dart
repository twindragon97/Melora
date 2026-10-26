// M27 C9b: el catalogo de maqueta ya no fabrica un `Artwork` con el id de la
// pista como respaldo. Una fila del servidor (`item.artwork == null`) pinta por
// `ArtworkImage.server`; las de maqueta conservan su `Artwork`.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/domain/artwork.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/mock/mock_catalog.dart' as mock_catalog;
import 'package:melora_client/mock/mock_permissions.dart';
import 'package:melora_client/state/catalog_controller.dart';
import 'package:melora_client/state/server_catalog_controller.dart';
import 'package:melora_client/ui/artwork_image.dart';
import 'package:melora_client/ui/track_row.dart';

import '../support/fake_catalog_repository.dart';

const String _artId = '11111111-2222-3333-4444-555555555555';

Track _trackWhere(bool Function(Track) test) =>
    mock_catalog.catalogTracks.firstWhere(test);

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
  late ProviderContainer container;

  setUp(() {
    container = ProviderContainer();
    addTearDown(container.dispose);
  });

  TrackListItem mockItem(Track track) => container
      .read(catalogControllerProvider.notifier)
      .buildTrackListItems(
        trackIds: <String>[track.id],
        viewerUserId: 'user-joel',
        viewerPermissions: mockRolePermissions[Role.listener]!,
      )
      .single;

  final Track withoutArtwork = _trackWhere(
    (Track t) => !mock_catalog.artworkById.containsKey(t.artworkId),
  );
  final Track withArtwork = _trackWhere(
    (Track t) => mock_catalog.artworkById.containsKey(t.artworkId),
  );

  test('pista de maqueta con portada conserva su Artwork', () {
    expect(
      mockItem(withArtwork).artwork,
      same(mock_catalog.artworkById[withArtwork.artworkId]),
    );
  });

  test('pista de maqueta sin entrada: Artwork con su artworkId, nunca el id '
      'de la pista', () {
    final Artwork artwork = mockItem(withoutArtwork).artwork!;

    expect(artwork.id, withoutArtwork.artworkId);
    expect(artwork.id, isNot(withoutArtwork.id));
  });

  testWidgets('fila del servidor con id pinta .server con ese id', (
    WidgetTester tester,
  ) async {
    final TrackListItem base = trackListItemFromResponse(
      buildAlbumDetailResponse().items.first,
    );
    final TrackListItem item = base.copyWith(
      track: base.track.copyWith(artworkId: _artId),
    );

    await _pumpRow(tester, item);

    final ArtworkImage cover = tester.widget<ArtworkImage>(
      find.byType(ArtworkImage),
    );
    expect(item.artwork, isNull);
    expect(cover.artwork, isNull);
    expect(cover.artworkId, _artId);
  });

  testWidgets('fila del servidor sin id pinta iniciales y no pide nada', (
    WidgetTester tester,
  ) async {
    final TrackListItem item = trackListItemFromResponse(
      buildAlbumDetailResponse().items.first,
    );

    await _pumpRow(tester, item);

    final ArtworkImage cover = tester.widget<ArtworkImage>(
      find.byType(ArtworkImage),
    );
    expect(item.artwork, isNull);
    expect(cover.artwork, isNull);
    expect(cover.artworkId, isNull);
    expect(
      find.descendant(
        of: find.byType(ArtworkImage),
        matching: find.byType(Text),
      ),
      findsOneWidget,
    );
  });

  testWidgets('fila de maqueta sigue en la rama de maqueta', (
    WidgetTester tester,
  ) async {
    await _pumpRow(tester, mockItem(withArtwork));

    expect(
      tester.widget<ArtworkImage>(find.byType(ArtworkImage)).artwork,
      isNotNull,
    );
  });
}
