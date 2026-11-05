// M23b: los proveedores de mixes funden las carátulas de la respuesta en el
// `ArtworkStore`; sin eso el cargador no tiene plantilla de url y las tarjetas
// de Home, la cabecera y las filas del mix salen sin carátula.

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/catalog_responses.dart';
import 'package:melora_client/data/api/mixes_repository.dart';
import 'package:melora_client/domain/server_artwork.dart';
import 'package:melora_client/state/artwork_store.dart';
import 'package:melora_client/state/mixes_providers.dart';
import 'package:melora_client/state/session_controller.dart';

import '../support/fake_signed_in_session.dart';
import '../support/search_screen_fixtures.dart';

Map<String, dynamic> _artwork(String id) => <String, dynamic>{
  'artwork_id': id,
  'url': 'http://melora.test/api/v1/media/artwork/$id/{profile}',
  'state': 'available',
  'blurhash': null,
  'expires_at': '2026-11-03T10:00:00Z',
  'inherited': false,
};

TrackListItemResponse _row(String artworkId) {
  final Map<String, dynamic> json = localTrackRowFixture();
  (json['track'] as Map<String, dynamic>)['artwork'] = _artwork(artworkId);
  return TrackListItemResponse.fromJson(json);
}

MixSummary _summary(List<String> tileIds) =>
    MixSummary.tryParse(<String, dynamic>{
      'id': 'mix-1',
      'kind': 'daily',
      'slot': 1,
      'generated_at': '2026-11-03T06:00:00Z',
      'item_count': 1,
      'artist_names': <String>['AC/DC'],
      'artwork': <Map<String, dynamic>>[
        for (final String id in tileIds) _artwork(id),
      ],
    })!;

AlbumSummaryResponse _album(String artworkId) =>
    AlbumSummaryResponse.fromJson(<String, dynamic>{
      'id': 'al-1',
      'title': 'The Razors Edge',
      'release_date': '1990-09-24',
      'release_type': 'album',
      'edition': 'standard',
      'total_tracks': 9,
      'artwork': _artwork(artworkId),
    });

class _Repository implements MixesRepository {
  /// Si no es null, las respuestas esperan a que se complete.
  Completer<void>? hold;

  @override
  Future<MixesResult<List<MixSummary>>> listMixes({
    required String baseUrl,
  }) async {
    await hold?.future;
    return MixesSuccess<List<MixSummary>>(<MixSummary>[
      _summary(<String>['tile-1', 'tile-2', 'tile-3', 'tile-4']),
    ]);
  }

  @override
  Future<MixesResult<MixDetail>> getMix({
    required String baseUrl,
    required String mixId,
  }) async {
    await hold?.future;
    return MixesSuccess<MixDetail>(
      MixDetail(
        summary: _summary(<String>['head-1']),
        version: 1,
        items: <TrackListItemResponse>[_row('row-1')],
      ),
    );
  }

  @override
  Future<MixesResult<MixSummary>> startRadio({
    required String baseUrl,
    required RadioEntryKind entryKind,
    required String entryId,
  }) => throw UnimplementedError('startRadio');

  @override
  Future<MixesResult<HomeRecommendations>> homeRecommendations({
    required String baseUrl,
  }) async {
    await hold?.future;
    return MixesSuccess<HomeRecommendations>(
      HomeRecommendations(
        quickPicks: <TrackListItemResponse>[_row('quick-1')],
        becauseYouPlayed: BecauseYouPlayed(
          seedArtistName: 'AC/DC',
          isNew: false,
          albums: <AlbumSummaryResponse>[_album('because-1')],
        ),
      ),
    );
  }
}

void main() {
  late ProviderContainer container;
  late _Repository repository;

  setUp(() {
    FakeSignedInSession.userId = 'user-a';
    repository = _Repository();
    container = ProviderContainer(
      overrides: [
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        mixesRepositoryProvider.overrideWithValue(repository),
      ],
    );
    addTearDown(container.dispose);
  });

  ServerArtwork? lookup(String id) =>
      container.read(artworkStoreProvider.notifier).lookup(id);

  test('mixesProvider funde las teselas del resumen', () async {
    final ProviderSubscription<Object?> keep = container.listen(
      mixesProvider,
      (_, _) {},
    );
    addTearDown(keep.close);
    await container.read(mixesProvider.future);

    expect(lookup('tile-1')?.urlTemplate, contains('{profile}'));
    expect(lookup('tile-4'), isNotNull);
  });

  test(
    'mixDetailProvider funde la cabecera y las pistas de las filas',
    () async {
      final ProviderSubscription<Object?> keep = container.listen(
        mixDetailProvider('mix-1'),
        (_, _) {},
      );
      addTearDown(keep.close);
      await container.read(mixDetailProvider('mix-1').future);

      expect(lookup('head-1'), isNotNull);
      expect(lookup('row-1')?.state, ServerArtworkState.available);
    },
  );

  test('homeRecommendationsProvider funde Quick picks y Because', () async {
    final ProviderSubscription<Object?> keep = container.listen(
      homeRecommendationsProvider,
      (_, _) {},
    );
    addTearDown(keep.close);
    await container.read(homeRecommendationsProvider.future);

    expect(lookup('quick-1'), isNotNull);
    expect(lookup('because-1'), isNotNull);
  });

  // CF16: la respuesta retenida es de quien pidió; si el almacén se reconstruye
  // (cierre de sesión) antes de que llegue, no puede fundirse en el siguiente.
  Future<void> expectDiscardedAfterStoreRebuild(
    ProviderSubscription<Object?> Function() listen,
    Future<Object?> Function() future,
    String artworkId,
  ) async {
    repository.hold = Completer<void>();
    final ProviderSubscription<Object?> keep = listen();
    addTearDown(keep.close);
    await Future<void>.delayed(Duration.zero);

    container.invalidate(artworkStoreProvider);
    repository.hold!.complete();
    await future();

    expect(lookup(artworkId), isNull);
  }

  test('mixesProvider descarta la respuesta si el almacén se reconstruyó', () {
    return expectDiscardedAfterStoreRebuild(
      () => container.listen(mixesProvider, (_, _) {}),
      () => container.read(mixesProvider.future),
      'tile-1',
    );
  });

  test('homeRecommendationsProvider descarta la respuesta tardía', () {
    return expectDiscardedAfterStoreRebuild(
      () => container.listen(homeRecommendationsProvider, (_, _) {}),
      () => container.read(homeRecommendationsProvider.future),
      'quick-1',
    );
  });

  test('mixDetailProvider descarta la respuesta tardía', () {
    return expectDiscardedAfterStoreRebuild(
      () => container.listen(mixDetailProvider('mix-1'), (_, _) {}),
      () => container.read(mixDetailProvider('mix-1').future),
      'row-1',
    );
  });
}
