// Álbum externo vivo (M10 v2 C2): tras pedir una descarga desde la página, el
// sondeo de `track-rows/lookup` sustituye la fila del proveedor por la del
// catálogo y mueve el recuadro de estado, sin volver a pedir la página al
// proveedor, y se para solo cuando no queda nada vivo.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/catalog_responses.dart';
import 'package:melora_client/data/api/external_download_repository.dart';
import 'package:melora_client/data/api/external_page_repository.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/data/api/search_responses.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/track.dart' show Availability;
import 'package:melora_client/domain/user.dart' show Permission;
import 'package:melora_client/features/search/external_album_screen.dart';
import 'package:melora_client/state/downloads_controller.dart'
    show downloadTickSchedulerProvider;
import 'package:melora_client/state/external_download_controller.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/server_catalog_controller.dart'
    show albumPollSchedulerProvider;
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_external_download_repository.dart';
import '../support/fake_external_page_repository.dart';
import '../support/fake_library_saves_repository.dart';
import '../support/search_screen_fixtures.dart';

const String _browseId = 'MPREb_abc';
const String _videoNine = 'vid-9aaaaaa';
const String _videoTen = 'vid-10bbbbb';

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

Map<String, dynamic> _providerRow(String videoId, String title) =>
    <String, dynamic>{
      'video_id': videoId,
      'title': title,
      'artists': <dynamic>['AC/DC'],
      'album_title': 'Live Album',
      'duration_ms': 200000,
      'explicit': false,
    };

TrackListItemResponse _catalogRow(String id, String title, String state) {
  final Map<String, dynamic> row = localTrackRowFixture();
  final Map<String, dynamic> track = Map<String, dynamic>.of(
    row['track'] as Map<String, dynamic>,
  );
  track['id'] = id;
  track['title'] = title;
  row['track'] = track;
  row['availability'] = state;
  row['available_actions'] = <dynamic>[];
  return TrackListItemResponse.fromJson(row);
}

ExternalPageResult<Map<String, TrackListItemResponse?>> _lookup(
  Map<String, TrackListItemResponse?> rows,
) => ExternalPageSuccess<Map<String, TrackListItemResponse?>>(rows);

class _Harness {
  _Harness(this.pages, this.polls, this.container);

  final FakeExternalPageRepository pages;

  /// Pulsos que el sondeo ha pedido programar y la prueba dispara a mano.
  final List<void Function()> polls;
  final ProviderContainer container;
}

Future<_Harness> _pump(WidgetTester tester, MeloraShell shell) async {
  tester.view.physicalSize = shell == MeloraShell.desktop
      ? const Size(1440, 4000)
      : const Size(412, 4000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);

  final Map<String, dynamic> onServer = localTrackRowFixture();
  final FakeExternalPageRepository pages = FakeExternalPageRepository(
    albumResult: ExternalPageSuccess<ExternalAlbumPage>(
      ExternalAlbumPage.fromJson(<String, dynamic>{
        'album': <String, dynamic>{
          'browse_id': _browseId,
          'title': 'Live Album',
          'artists': <dynamic>['AC/DC'],
          'year': 1992,
        },
        'tracks': <dynamic>[
          onServer,
          _providerRow(_videoNine, 'Nine'),
          _providerRow(_videoTen, 'Ten'),
        ],
        'external': <String, dynamic>{'status': 'ok'},
      }),
    ),
  );
  final List<void Function()> polls = <void Function()>[];
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        platformOverrideProvider.overrideWithValue(shell),
        toastSchedulerProvider.overrideWithValue((_, _) {}),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        downloadTickSchedulerProvider.overrideWithValue((_, _) => () {}),
        externalRefreshDelaySchedulerProvider.overrideWithValue((
          Duration _,
          void Function() onElapsed,
        ) {
          onElapsed();
          return () {};
        }),
        albumPollSchedulerProvider.overrideWithValue(
          (Duration _, void Function() onElapsed) => polls.add(onElapsed),
        ),
        librarySavesRepositoryProvider.overrideWithValue(
          FakeLibrarySavesRepository(),
        ),
        sessionControllerProvider.overrideWith(_SessionWithServer.new),
        externalPageRepositoryProvider.overrideWithValue(pages),
        externalDownloadRepositoryProvider.overrideWithValue(
          FakeExternalDownloadRepository(acceptedExternalDownload),
        ),
      ],
      child: MaterialApp(
        theme: shell == MeloraShell.desktop
            ? MeloraTheme.desktop()
            : MeloraTheme.mobile(),
        home: const Scaffold(body: ExternalAlbumScreen(browseId: _browseId)),
      ),
    ),
  );
  await tester.pump();
  await tester.pump();
  return _Harness(
    pages,
    polls,
    ProviderScope.containerOf(tester.element(find.byType(Scaffold).first)),
  );
}

Future<void> _requestNine(WidgetTester tester) async {
  await tester.tap(find.text('Nine'));
  await tester.pumpAndSettle();
  await tester.tap(find.text(AppStrings.downloadConfirmAction).last);
  await tester.pumpAndSettle();
}

String _chip(int count, Availability availability) =>
    '$count ${AppStrings.availabilityLabel(availability, MeloraShell.mobile)}';

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    group('${shell.name}:', () {
      testWidgets('un pulso cambia la fila externa por la del catálogo', (
        tester,
      ) async {
        final _Harness harness = await _pump(tester, shell);
        expect(find.text(_chip(1, Availability.available)), findsOneWidget);
        expect(find.text(_chip(2, Availability.notAvailable)), findsOneWidget);

        harness.pages.lookupResults = [
          _lookup({_videoNine: _catalogRow('t-9', 'Nine', 'downloading')}),
          _lookup({_videoNine: _catalogRow('t-9', 'Nine', 'available')}),
        ];
        await _requestNine(tester);

        // Un pulso inmediato al pedir, antes de cualquier temporizador.
        expect(harness.pages.lookupCalls.length, 1);
        expect(harness.pages.lookupCalls.single, <String>[
          _videoNine,
          _videoTen,
        ]);
        expect(find.text(_chip(1, Availability.downloading)), findsOneWidget);
        expect(find.text(_chip(1, Availability.notAvailable)), findsOneWidget);
        expect(harness.polls.length, 1);

        harness.polls.single();
        await tester.pumpAndSettle();

        expect(harness.pages.lookupCalls.length, 2);
        expect(find.text(_chip(2, Availability.available)), findsOneWidget);
        expect(find.text(_chip(1, Availability.notAvailable)), findsOneWidget);
        expect(find.text('Nine'), findsOneWidget);
      });

      testWidgets('sin nada vivo no se programa otro pulso', (tester) async {
        final _Harness harness = await _pump(tester, shell);
        harness.pages.lookupResults = [
          _lookup({_videoNine: _catalogRow('t-9', 'Nine', 'downloading')}),
          _lookup({_videoNine: _catalogRow('t-9', 'Nine', 'available')}),
        ];
        await _requestNine(tester);
        harness.polls.single();
        await tester.pumpAndSettle();

        expect(harness.polls.length, 1);
      });

      testWidgets('un pulso que llega tras salir de la pantalla se ignora', (
        tester,
      ) async {
        final _Harness harness = await _pump(tester, shell);
        harness.pages.lookupResults = [
          _lookup({_videoNine: _catalogRow('t-9', 'Nine', 'downloading')}),
        ];
        await _requestNine(tester);
        expect(harness.polls.length, 1);

        await tester.pumpWidget(const SizedBox.shrink());
        harness.polls.single();
        await tester.pump();

        expect(harness.pages.lookupCalls.length, 1);
      });

      testWidgets('sondear no vuelve a pedir la página al proveedor', (
        tester,
      ) async {
        final _Harness harness = await _pump(tester, shell);
        harness.pages.lookupResults = [
          _lookup({_videoNine: _catalogRow('t-9', 'Nine', 'downloading')}),
        ];
        await _requestNine(tester);
        // Una descarga terminada recargaba antes las páginas externas.
        harness.container
            .read(externalDownloadCompletionsProvider.notifier)
            .increment();
        await tester.pumpAndSettle();
        harness.polls.single();
        await tester.pumpAndSettle();

        expect(harness.pages.albumCalls, <String>[_browseId]);
      });
    });
  }
}
