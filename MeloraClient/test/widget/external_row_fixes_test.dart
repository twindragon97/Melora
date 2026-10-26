// Arreglos de la revisión (c) de M7 sobre las filas del proveedor: M2 (el
// corazón «Like» no debe aparecer en escritorio, va el andamiaje de Download),
// B3 (sin duración no se pinta «0:00») y B4 se prueba en
// `data/search_responses_test.dart`.

import 'package:flutter/material.dart' hide SearchController;
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/external_page_repository.dart';
import 'package:melora_client/data/api/search_responses.dart';
import 'package:melora_client/features/search/desktop_search_screen.dart';
import 'package:melora_client/features/search/external_album_screen.dart';
import 'package:melora_client/features/search/external_track_item.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/domain/user.dart' show Permission;
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/state/external_download_controller.dart';
import 'package:melora_client/state/external_page_providers.dart';
import 'package:melora_client/state/search_controller.dart';
import 'package:melora_client/state/search_query_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';
import 'package:melora_client/ui/track_table_row.dart';

import '../support/search_screen_fixtures.dart';

const String _externalTitle = 'Thunderstruck (Live) <b>x</b>';

ExternalTrackRow _row({int? durationMs}) =>
    ExternalTrackRow.fromJson(<String, dynamic>{
      'video_id': 'vid-1',
      'title': 'Sin duracion',
      'artists': <dynamic>['AC/DC'],
      'album_title': null,
      'duration_ms': durationMs,
      'explicit': false,
    });

Finder _inRow(String title, Finder matching) => find.descendant(
  of: find.ancestor(of: find.text(title), matching: find.byType(TrackTableRow)),
  matching: matching,
);

/// Sesión con el permiso de descargar: sin él la fila externa no ofrece
/// Download (B2).
class _CanDownloadSession extends SessionController {
  @override
  SessionState build() => const SessionState.initial().copyWith(
    permissions: const <Permission>{Permission.downloadsRequest},
  );
}

class _AlreadyRequested extends ExternalDownloadController {
  @override
  ExternalDownloadState build() => const ExternalDownloadState(
    availabilityByVideoId: <String, Availability>{'vid-1': Availability.queued},
  );
}

void main() {
  testWidgets('M2: la fila externa de la búsqueda de escritorio no tiene '
      'corazón y sí el andamiaje de Download', (tester) async {
    tester.view.physicalSize = const Size(1440, 4000);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          sessionControllerProvider.overrideWith(_CanDownloadSession.new),
          searchControllerProvider.overrideWith(
            () => StubSearchController(
              loadedSearchState(searchResponseFixture()),
            ),
          ),
        ],
        child: MaterialApp(
          theme: MeloraTheme.desktop(),
          home: const Scaffold(body: DesktopSearchScreen()),
        ),
      ),
    );
    ProviderScope.containerOf(
      tester.element(find.byType(DesktopSearchScreen)),
    ).read(searchQueryControllerProvider.notifier).set('acdc');
    await tester.pump();

    expect(
      _inRow(_externalTitle, find.byIcon(Icons.favorite_border_rounded)),
      findsNothing,
    );
    expect(
      _inRow(_externalTitle, find.text(AppStrings.actionDownload)),
      findsOneWidget,
    );
  });

  testWidgets('M2: lo mismo en la página de álbum externa de escritorio', (
    tester,
  ) async {
    tester.view.physicalSize = const Size(1440, 4000);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    final ExternalAlbumPage page = ExternalAlbumPage.fromJson(<String, dynamic>{
      'album': <String, dynamic>{
        'browse_id': 'MPREb_abc',
        'title': 'Live Album',
        'artists': <dynamic>['AC/DC'],
        'year': 1992,
      },
      'tracks': <dynamic>[
        <String, dynamic>{
          'video_id': 'vid-9',
          'title': 'Only On Provider',
          'artists': <dynamic>['AC/DC'],
          'album_title': 'Live Album',
          'duration_ms': null,
          'explicit': false,
        },
      ],
      'external': <String, dynamic>{'status': 'ok'},
    });
    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          platformOverrideProvider.overrideWithValue(MeloraShell.desktop),
          sessionControllerProvider.overrideWith(_CanDownloadSession.new),
          externalAlbumPageProvider.overrideWith(
            (ref, String browseId) async => ExternalPageSuccess(page),
          ),
        ],
        child: MaterialApp(
          theme: MeloraTheme.desktop(),
          home: const Scaffold(
            body: ExternalAlbumScreen(browseId: 'MPREb_abc'),
          ),
        ),
      ),
    );
    await tester.pump();
    await tester.pump();

    expect(
      _inRow('Only On Provider', find.byIcon(Icons.favorite_border_rounded)),
      findsNothing,
    );
    expect(
      _inRow('Only On Provider', find.text(AppStrings.actionDownload)),
      findsOneWidget,
    );
    // B3 en la misma pantalla: `duration_ms: null` no pinta «0:00».
    expect(_inRow('Only On Provider', find.text('0:00')), findsNothing);
  });

  test('B3: sin duration_ms la duración del item es desconocida', () {
    expect(externalTrackListItem(_row()).duration, isNull);
    expect(
      externalTrackListItem(_row(durationMs: 300000)).duration,
      const Duration(minutes: 5),
    );
  });

  testWidgets('B3: TrackTableRow no pinta «0:00» sin duración y sí con ella', (
    tester,
  ) async {
    Future<void> pump(ExternalTrackRow row) => tester.pumpWidget(
      ProviderScope(
        child: MaterialApp(
          theme: MeloraTheme.desktop(),
          home: Scaffold(
            body: SizedBox(
              width: 900,
              child: TrackTableRow(
                index: 0,
                item: externalTrackListItem(row),
                isNowPlaying: false,
              ),
            ),
          ),
        ),
      ),
    );

    await pump(_row());
    expect(find.text('0:00'), findsNothing);
    await pump(_row(durationMs: 300000));
    expect(find.text('5:00'), findsOneWidget);
  });

  testWidgets('B1: tras un éxito la fila externa de escritorio no tiene '
      'corazón', (tester) async {
    tester.view.physicalSize = const Size(1440, 4000);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          searchControllerProvider.overrideWith(
            () => StubSearchController(
              loadedSearchState(searchResponseFixture()),
            ),
          ),
          externalDownloadControllerProvider.overrideWith(
            _AlreadyRequested.new,
          ),
        ],
        child: MaterialApp(
          theme: MeloraTheme.desktop(),
          home: const Scaffold(body: DesktopSearchScreen()),
        ),
      ),
    );
    ProviderScope.containerOf(
      tester.element(find.byType(DesktopSearchScreen)),
    ).read(searchQueryControllerProvider.notifier).set('acdc');
    await tester.pump();

    expect(
      _inRow(_externalTitle, find.byIcon(Icons.favorite_border_rounded)),
      findsNothing,
    );
    expect(
      _inRow(_externalTitle, find.text(AppStrings.actionDownload)),
      findsNothing,
    );
  });

  testWidgets('B1: el parámetro por defecto conserva el corazón del catálogo', (
    tester,
  ) async {
    final TrackListItem requested = externalTrackListItem(_row()).copyWith(
      availability: Availability.queued,
      // M10 C4: el corazón sólo sale si la fila trae `like`.
      availableActions: const <TrackAction>[TrackAction.like],
    );
    Future<void> pump({required bool showLikeHeart}) => tester.pumpWidget(
      ProviderScope(
        child: MaterialApp(
          theme: MeloraTheme.desktop(),
          home: Scaffold(
            body: SizedBox(
              width: 900,
              child: showLikeHeart
                  ? TrackTableRow(
                      index: 0,
                      item: requested,
                      isNowPlaying: false,
                    )
                  : TrackTableRow(
                      index: 0,
                      item: requested,
                      isNowPlaying: false,
                      showLikeHeart: false,
                    ),
            ),
          ),
        ),
      ),
    );

    await pump(showLikeHeart: true);
    expect(find.byIcon(Icons.favorite_border_rounded), findsOneWidget);
    await pump(showLikeHeart: false);
    expect(find.byIcon(Icons.favorite_border_rounded), findsNothing);
  });

  test('B2: sin downloads.request la fila externa no ofrece Download; con el '
      'permiso, sí', () {
    final TrackListItem item = externalTrackListItem(_row());
    const ExternalDownloadState none = ExternalDownloadState();

    expect(
      externalItemWithDownloadState(
        item,
        none,
        permissions: const <Permission>{},
      ).availableActions,
      isEmpty,
    );
    expect(
      externalItemWithDownloadState(
        item,
        none,
        permissions: const <Permission>{Permission.downloadsRequest},
      ).availableActions,
      contains(TrackAction.download),
    );
  });

  test('R18-L1: un notAvailable local (sondeo cancelled) ofrece Download con '
      'permiso, nada sin él; en vuelo sigue sin acciones', () {
    final TrackListItem item = externalTrackListItem(_row());
    final String id = item.track.id;
    ExternalDownloadState local(Availability a) => ExternalDownloadState(
      availabilityByVideoId: <String, Availability>{id: a},
    );
    const Set<Permission> allowed = <Permission>{Permission.downloadsRequest};

    expect(
      externalItemWithDownloadState(
        item,
        local(Availability.notAvailable),
        permissions: allowed,
      ).availableActions,
      <TrackAction>[TrackAction.download],
    );
    expect(
      externalItemWithDownloadState(
        item,
        local(Availability.notAvailable),
        permissions: const <Permission>{},
      ).availableActions,
      isEmpty,
    );
    expect(
      externalItemWithDownloadState(
        item,
        ExternalDownloadState(
          inFlightVideoIds: <String>{id},
          availabilityByVideoId: <String, Availability>{
            id: Availability.notAvailable,
          },
        ),
        permissions: allowed,
      ).availableActions,
      isEmpty,
    );
  });
}
