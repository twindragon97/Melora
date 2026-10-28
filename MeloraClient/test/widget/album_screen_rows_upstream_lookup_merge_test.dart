// D-258 (B1): la consulta `track-rows/lookup` no trae `upstream` y conserva
// `download` en las acciones. Una fila de la página marcada como retirada del
// proveedor debe conservar la marca y no recuperar Download al ser sustituida
// por la de la consulta; una fila sin marca se sustituye como siempre.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/catalog_responses.dart';
import 'package:melora_client/data/api/external_page_repository.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/user.dart' show Permission;
import 'package:melora_client/data/api/album_page.dart';
import 'package:melora_client/data/api/album_repository.dart';
import 'package:melora_client/features/album/album_screen.dart';
import 'package:melora_client/state/external_album_live_rows.dart'
    show externalAlbumLiveRowsProvider;
import 'package:melora_client/state/external_download_controller.dart'
    show downloadTickSchedulerProvider;
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/album_page_json.dart';
import '../support/fake_album_repository.dart';
import '../support/fake_external_page_repository.dart';
import '../support/fake_library_saves_repository.dart';
import '../support/search_screen_fixtures.dart';

const String _browseId = 'MPREb_abc';
const String _albumRef = 'ytm:MPREb_abc';
const String _videoId = 'vid-cat0001';

class _SessionWithServer extends SessionController {
  @override
  SessionState build() => const SessionState.initial().copyWith(
    permissions: const <Permission>{Permission.downloadsRequest},
    server: const ServerInfo(
      serverName: 'Melora',
      url: 'http://melora.test',
      productId: 'melora',
      apiVersion: 'v1',
      minimumClientVersion: '1.0.0',
      authenticationRequired: true,
      serverVersion: '1.4.0',
      serverFeatures: <String>[],
    ),
  );
}

Map<String, dynamic> _rowJson({required bool pageRow, required bool marked}) {
  final Map<String, dynamic> row = localTrackRowFixture();
  final Map<String, dynamic> track = Map<String, dynamic>.of(
    row['track'] as Map<String, dynamic>,
  );
  track['availability'] = 'metadata_only';
  row['track'] = track;
  row['availability'] = 'not_available';
  row['audio'] = null;
  row['video_id'] = _videoId;
  // La página de un álbum marcado ya viene sin Download; la consulta no.
  row['available_actions'] = pageRow && marked
      ? <dynamic>[]
      : <dynamic>['download'];
  if (pageRow && marked) {
    row['upstream'] = <String, dynamic>{'available': false};
  }
  return row;
}

Future<FakeExternalPageRepository> _pump(
  WidgetTester tester, {
  required MeloraShell shell,
  required bool marked,
}) async {
  tester.view.physicalSize = shell == MeloraShell.desktop
      ? const Size(1600, 1000)
      : const Size(412, 4000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);

  final FakeAlbumRepository albums = FakeAlbumRepository(
    <String, ExternalPageResult<AlbumPage>>{
      _albumRef: ExternalPageSuccess<AlbumPage>(
        AlbumPage.fromJson(
          albumPageJson(
            source: 'youtube_music',
            canonicalRef: _albumRef,
            albumId: null,
            browseId: _browseId,
            title: 'Live Album',
            items: <Map<String, dynamic>>[
              _rowJson(pageRow: true, marked: marked),
            ],
          ),
        ),
      ),
    },
  );
  final FakeExternalPageRepository pages = FakeExternalPageRepository();
  pages.lookupResults = [
    ExternalPageSuccess<Map<String, TrackListItemResponse?>>(
      <String, TrackListItemResponse?>{
        _videoId: TrackListItemResponse.fromJson(
          _rowJson(pageRow: false, marked: marked),
        ),
      },
    ),
  ];
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        platformOverrideProvider.overrideWithValue(shell),
        toastSchedulerProvider.overrideWithValue((_, _) {}),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        downloadTickSchedulerProvider.overrideWithValue((_, _) => () {}),
        librarySavesRepositoryProvider.overrideWithValue(
          FakeLibrarySavesRepository(),
        ),
        sessionControllerProvider.overrideWith(_SessionWithServer.new),
        externalPageRepositoryProvider.overrideWithValue(pages),
        albumRepositoryProvider.overrideWithValue(albums),
      ],
      child: MaterialApp(
        theme: shell == MeloraShell.desktop
            ? MeloraTheme.desktop()
            : MeloraTheme.mobile(),
        home: const Scaffold(body: AlbumScreen(albumRef: _albumRef)),
      ),
    ),
  );
  await tester.pump();
  await tester.pump();
  return pages;
}

void main() {
  for (final MeloraShell shell in <MeloraShell>[
    MeloraShell.mobile,
    MeloraShell.desktop,
  ]) {
    group(shell.name, () {
      testWidgets('la fila marcada conserva la marca y no recupera Download '
          'cuando la consulta la sustituye', (tester) async {
        final FakeExternalPageRepository pages = await _pump(
          tester,
          shell: shell,
          marked: true,
        );
        expect(find.text(AppStrings.trackNoLongerAvailable), findsOneWidget);

        ProviderScope.containerOf(
          tester.element(find.byType(AlbumScreen)),
        ).read(externalAlbumLiveRowsProvider(_browseId).notifier).reread();
        await tester.pumpAndSettle();

        expect(pages.lookupCalls, isNotEmpty);
        expect(find.text(AppStrings.trackNoLongerAvailable), findsOneWidget);
        expect(find.text(AppStrings.actionDownload), findsNothing);
      });

      testWidgets('la fila sin marca se sustituye por la de la consulta', (
        tester,
      ) async {
        final FakeExternalPageRepository pages = await _pump(
          tester,
          shell: shell,
          marked: false,
        );

        ProviderScope.containerOf(
          tester.element(find.byType(AlbumScreen)),
        ).read(externalAlbumLiveRowsProvider(_browseId).notifier).reread();
        await tester.pumpAndSettle();

        expect(pages.lookupCalls, isNotEmpty);
        expect(find.text(AppStrings.trackNoLongerAvailable), findsNothing);
      });
    });
  }
}
