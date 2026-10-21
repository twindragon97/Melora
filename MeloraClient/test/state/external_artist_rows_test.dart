// M19 C7d: la página de un artista externo relee sus filas con
// `track-rows/lookup` cuando llega una foto del canal.

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/catalog_responses.dart';
import 'package:melora_client/data/api/external_page_repository.dart';
import 'package:melora_client/state/external_artist_rows.dart';
import 'package:melora_client/state/session_controller.dart';

import '../support/fake_external_page_repository.dart';
import '../support/fake_signed_in_session.dart';
import '../support/search_screen_fixtures.dart';

void main() {
  late FakeExternalPageRepository pages;
  late ProviderContainer container;
  const String browseId = 'UC-artist';

  setUp(() {
    FakeSignedInSession.userId = 'user-a';
    pages = FakeExternalPageRepository();
    container = ProviderContainer(
      overrides: [
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        externalPageRepositoryProvider.overrideWithValue(pages),
      ],
    );
    addTearDown(container.dispose);
    container.listen(externalArtistRowsProvider(browseId), (_, _) {});
  });

  ExternalArtistRows notifier() =>
      container.read(externalArtistRowsProvider(browseId).notifier);

  test(
    'reread guarda las filas que el catalogo ya conoce, por video_id',
    () async {
      final TrackListItemResponse row = TrackListItemResponse.fromJson(
        localTrackRowFixture(),
      );
      pages.lookupResults = [
        ExternalPageSuccess<Map<String, TrackListItemResponse?>>(
          <String, TrackListItemResponse?>{'vid-1': row, 'vid-2': null},
        ),
      ];

      await notifier().reread(<String>['vid-1', 'vid-2']);

      expect(pages.lookupCalls, <List<String>>[
        <String>['vid-1', 'vid-2'],
      ]);
      expect(
        container.read(externalArtistRowsProvider(browseId)).keys,
        <String>['vid-1'],
      );
    },
  );

  test('sin video_id no hay red; un fallo conserva lo que habia', () async {
    final TrackListItemResponse row = TrackListItemResponse.fromJson(
      localTrackRowFixture(),
    );
    pages.lookupResults = [
      ExternalPageSuccess<Map<String, TrackListItemResponse?>>(
        <String, TrackListItemResponse?>{'vid-1': row},
      ),
      const ExternalPageFailure<Map<String, TrackListItemResponse?>>(
        ExternalPageError.network,
      ),
    ];

    await notifier().reread(const <String>[]);
    expect(pages.lookupCalls, isEmpty);

    await notifier().reread(<String>['vid-1']);
    await notifier().reread(<String>['vid-1']);

    expect(pages.lookupCalls, hasLength(2));
    expect(container.read(externalArtistRowsProvider(browseId)).keys, <String>[
      'vid-1',
    ]);
  });
}
