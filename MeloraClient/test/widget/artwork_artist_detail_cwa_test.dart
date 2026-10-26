// M27 CWa: el detalle de artista del catalogo lee su propio `artwork`
// (servidor S8b). El cuerpo se analiza con `ArtistDetailResponse.fromJson`
// para ejercitar el analisis real, no un objeto ya construido.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/catalog_repository.dart';
import 'package:melora_client/data/api/catalog_responses.dart';
import 'package:melora_client/data/api/catalog_result.dart';
import 'package:melora_client/features/catalog/catalog_artist_screen.dart';
import 'package:melora_client/state/artwork_store.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/ui/artwork_image.dart';

import '../support/fake_catalog_repository.dart';
import '../support/fake_signed_in_session.dart';

const String _id = '11111111-2222-3333-4444-555555555555';

class _SessionOnServer extends FakeSignedInSession {}

Map<String, dynamic> _body({
  Map<String, dynamic>? artwork,
  bool extra = false,
}) => <String, dynamic>{
  'id': 'artist-1',
  'name': 'Test Artist',
  'albums': <Object?>[],
  'artwork': ?artwork,
  if (extra) 'campo_futuro': <String, dynamic>{'x': 1},
};

Finder _serverCover(String id) => find.byWidgetPredicate(
  (Widget widget) =>
      widget is ArtworkImage &&
      widget.artwork == null &&
      widget.artworkId == id,
);

Future<ProviderContainer> _pump(
  WidgetTester tester,
  Map<String, dynamic> body,
) async {
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
        sessionControllerProvider.overrideWith(_SessionOnServer.new),
        catalogRepositoryProvider.overrideWithValue(
          FakeCatalogRepository(
            getArtistHandler:
                ({required String baseUrl, required String artistId}) async =>
                    ArtistDetailSuccess(ArtistDetailResponse.fromJson(body)),
          ),
        ),
      ],
      child: MaterialApp(
        theme: MeloraTheme.mobile(),
        home: const CatalogArtistScreen(artistId: 'artist-1'),
      ),
    ),
  );
  for (int i = 0; i < 10; i++) {
    await tester.pump(const Duration(milliseconds: 100));
  }
  return ProviderScope.containerOf(
    tester.element(find.byType(CatalogArtistScreen)),
  );
}

void main() {
  testWidgets('un artista con artwork llega al almacen y el hero pinta '
      'ArtworkImage.server', (WidgetTester tester) async {
    final ProviderContainer container = await _pump(
      tester,
      _body(
        artwork: <String, dynamic>{
          'artwork_id': _id,
          'state': 'pending',
          'url': '/api/v1/media/artwork/$_id/{profile}?ticket=t',
        },
      ),
    );

    expect(container.read(artworkStoreProvider).containsKey(_id), isTrue);
    expect(_serverCover(_id), findsWidgets);
  });

  testWidgets('sin artwork quedan las iniciales y ningun id .server', (
    WidgetTester tester,
  ) async {
    final ProviderContainer container = await _pump(tester, _body());

    expect(container.read(artworkStoreProvider), isEmpty);
    expect(_serverCover('artist-1'), findsNothing);
    expect(find.text('TA'), findsWidgets);
  });

  test('un campo extra desconocido no rompe el analisis', () {
    final ArtistDetailResponse withArtwork = ArtistDetailResponse.fromJson(
      _body(
        extra: true,
        artwork: <String, dynamic>{'artwork_id': _id, 'campo_nuevo': 1},
      ),
    );
    final ArtistDetailResponse without = ArtistDetailResponse.fromJson(
      _body(extra: true),
    );

    expect(withArtwork.artwork?.artworkId, _id);
    expect(without.artwork, isNull);
    expect(without.name, 'Test Artist');
  });
}
