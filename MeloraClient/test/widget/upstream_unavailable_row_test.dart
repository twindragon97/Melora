// D-258 (C2): una fila que el servidor marca como retirada del proveedor se
// pinta apagada con «No longer available», sin Download, y la etiqueta llega a
// los lectores de pantalla. Cubre el parseo y las dos presentaciones.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/album_page.dart';
import 'package:melora_client/data/api/catalog_responses.dart';
import 'package:melora_client/data/api/external_page_repository.dart';
import 'package:melora_client/data/api/search_responses.dart';
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/state/server_catalog_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';
import 'package:melora_client/ui/track_row.dart';
import 'package:melora_client/ui/track_table_row.dart';

import '../data/external_page_responses_test.dart' show catalogTrackRow;
import '../support/ytm_album_fixture.dart';

Map<String, dynamic> _row({Object? upstream, bool withAudio = false}) {
  final Map<String, dynamic> row = catalogTrackRow();
  row['availability'] = withAudio ? 'available' : 'not_available';
  row['available_actions'] = withAudio ? <dynamic>['play'] : <dynamic>[];
  if (!withAudio) {
    row['audio'] = null;
  }
  if (upstream != null) {
    row['upstream'] = upstream;
  }
  return row;
}

TrackListItem _item({required bool marked, bool withAudio = false}) =>
    trackListItemFromResponse(
      TrackListItemResponse.fromJson(
        _row(
          upstream: marked ? <String, dynamic>{'available': false} : null,
          withAudio: withAudio,
        ),
      ),
    );

Widget _wrap(Widget child, ThemeData theme) => ProviderScope(
  child: MaterialApp(
    theme: theme,
    home: Scaffold(
      body: Center(child: SizedBox(width: 900, child: child)),
    ),
  ),
);

void main() {
  group('parseo', () {
    test('upstream.available false se lee como false', () {
      final TrackListItemResponse row = TrackListItemResponse.fromJson(
        _row(upstream: <String, dynamic>{'available': false}),
      );
      expect(row.upstreamAvailable, isFalse);
    });

    test('sin clave upstream queda null', () {
      expect(TrackListItemResponse.fromJson(_row()).upstreamAvailable, isNull);
    });

    test('la página del álbum propaga la marca a la fila', () async {
      final ExternalPageResult<AlbumPage> result = await fakeYtmAlbum(
        browseId: 'MPREb_one',
        title: 'Back In Black',
        items: <Map<String, dynamic>>[
          _row(upstream: <String, dynamic>{'available': false}),
        ],
      ).page(baseUrl: 'http://melora.test', ref: ytmAlbumRef('MPREb_one'));
      final AlbumPage page = (result as ExternalPageSuccess<AlbumPage>).page;
      final ExternalPageTrackOnServer track =
          page.items.single as ExternalPageTrackOnServer;
      expect(track.row.upstreamAvailable, isFalse);
      expect(
        trackListItemFromResponse(track.row).isUpstreamUnavailable,
        isTrue,
      );
    });
  });

  group('móvil', () {
    Future<void> pump(WidgetTester tester, TrackListItem item) =>
        tester.pumpWidget(
          _wrap(
            TrackRow(item: item, isNowPlaying: false),
            MeloraTheme.mobile(),
          ),
        );

    testWidgets(
      'la marcada enseña la etiqueta, la anuncia y no ofrece Download',
      (WidgetTester tester) async {
        final SemanticsHandle handle = tester.ensureSemantics();
        await pump(tester, _item(marked: true));

        expect(find.text(AppStrings.trackNoLongerAvailable), findsOneWidget);
        expect(
          find.bySemanticsLabel(RegExp(AppStrings.trackNoLongerAvailable)),
          findsWidgets,
        );
        expect(find.text(AppStrings.actionDownload), findsNothing);
        handle.dispose();
      },
    );

    testWidgets('la marcada con audio sigue ofreciendo reproducir', (
      WidgetTester tester,
    ) async {
      await pump(tester, _item(marked: true, withAudio: true));

      expect(find.text(AppStrings.trackNoLongerAvailable), findsOneWidget);
      expect(find.text(AppStrings.actionDownload), findsNothing);
    });

    testWidgets('la no marcada no lleva la etiqueta', (
      WidgetTester tester,
    ) async {
      await pump(tester, _item(marked: false));

      expect(find.text(AppStrings.trackNoLongerAvailable), findsNothing);
    });
  });

  group('escritorio', () {
    Future<void> pump(
      WidgetTester tester,
      TrackListItem item, {
      bool scaffold = false,
    }) => tester.pumpWidget(
      _wrap(
        TrackTableRow(
          index: 1,
          item: item,
          isNowPlaying: false,
          showDisabledDownloadScaffold: scaffold,
        ),
        MeloraTheme.desktop(),
      ),
    );

    testWidgets(
      'la marcada enseña la etiqueta, la anuncia y no ofrece Download',
      (WidgetTester tester) async {
        final SemanticsHandle handle = tester.ensureSemantics();
        await pump(tester, _item(marked: true), scaffold: true);

        expect(find.text(AppStrings.trackNoLongerAvailable), findsOneWidget);
        expect(
          find.bySemanticsLabel(RegExp(AppStrings.trackNoLongerAvailable)),
          findsWidgets,
        );
        expect(find.text(AppStrings.actionDownload), findsNothing);
        handle.dispose();
      },
    );

    testWidgets('la no marcada no lleva la etiqueta', (
      WidgetTester tester,
    ) async {
      await pump(tester, _item(marked: false));

      expect(find.text(AppStrings.trackNoLongerAvailable), findsNothing);
    });
  });
}
