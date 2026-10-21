// M19 C7d: la foto del canal hace que la página de un álbum externo consulte
// sus filas una vez (`track-rows/lookup`), sin esperar al sondeo propio.

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/catalog_responses.dart';
import 'package:melora_client/data/api/external_page_repository.dart';
import 'package:melora_client/state/external_album_live_rows.dart';
import 'package:melora_client/state/server_catalog_controller.dart'
    show albumPollSchedulerProvider;
import 'package:melora_client/state/session_controller.dart';

import '../support/fake_external_page_repository.dart';
import '../support/fake_signed_in_session.dart';
import '../support/playlist_download_fakes.dart' show ManualPollScheduler;
import '../support/search_screen_fixtures.dart';

void main() {
  test(
    'reread consulta los video_id de la página y sustituye la fila hallada',
    () async {
      FakeSignedInSession.userId = 'user-a';
      final FakeExternalPageRepository pages = FakeExternalPageRepository();
      final ProviderContainer container = ProviderContainer(
        overrides: [
          sessionControllerProvider.overrideWith(FakeSignedInSession.new),
          externalPageRepositoryProvider.overrideWithValue(pages),
          albumPollSchedulerProvider.overrideWithValue(
            ManualPollScheduler().call,
          ),
        ],
      );
      addTearDown(container.dispose);
      const String browseId = 'MPREb_x';
      container.listen(externalAlbumLiveRowsProvider(browseId), (_, _) {});
      final ExternalAlbumLiveRows notifier = container.read(
        externalAlbumLiveRowsProvider(browseId).notifier,
      );
      notifier.watch(<String>['vid-1']);
      expect(pages.lookupCalls, isEmpty, reason: 'nada vivo: no consulta sola');
      pages.lookupResults = [
        ExternalPageSuccess<Map<String, TrackListItemResponse?>>(
          <String, TrackListItemResponse?>{
            'vid-1': TrackListItemResponse.fromJson(localTrackRowFixture()),
          },
        ),
      ];

      notifier.reread();
      await pumpEventQueue();

      expect(pages.lookupCalls, <List<String>>[
        <String>['vid-1'],
      ]);
      expect(
        container.read(externalAlbumLiveRowsProvider(browseId)).keys,
        <String>['vid-1'],
      );
    },
  );
}
