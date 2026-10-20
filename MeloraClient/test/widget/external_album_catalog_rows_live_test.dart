// Álbum externo vivo, filas del catálogo (M10 v2 C2b): una pista que el
// servidor ya casó pero sin audio se descarga por el camino del catálogo
// (`POST /me/downloads`). Con `video_id` en la fila, el sondeo de
// `track-rows/lookup` la sigue y mueve el recuadro de estado; sin él, la fila
// no se sondea.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/catalog_responses.dart';
import 'package:melora_client/data/api/downloads_repository.dart';
import 'package:melora_client/data/api/downloads_responses.dart';
import 'package:melora_client/data/api/external_page_repository.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/data/api/matching_repository.dart';
import 'package:melora_client/data/api/matching_responses.dart';
import 'package:melora_client/data/api/search_responses.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/track.dart' show Availability;
import 'package:melora_client/domain/user.dart' show Permission;
import 'package:melora_client/features/search/external_album_screen.dart';
import 'package:melora_client/state/external_download_controller.dart'
    show downloadTickSchedulerProvider;
import 'package:melora_client/state/external_album_live_rows.dart'
    show catalogDownloadRequestedProvider;
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/server_catalog_controller.dart'
    show albumPollSchedulerProvider;
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_external_page_repository.dart';
import '../support/fake_library_saves_repository.dart';
import '../support/search_screen_fixtures.dart';

const String _browseId = 'MPREb_abc';
const String _catalogVideoId = 'vid-cat0001';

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

class _ResolvedAutoMatching implements MatchingRepository {
  @override
  Future<ResolutionRequestResult> requestResolution({
    required String baseUrl,
    required String trackId,
  }) async => const ResolutionRequestSuccess(
    ResolutionRequestResponse(
      id: null,
      state: 'resolved_auto',
      needsYourPick: false,
    ),
  );

  @override
  Future<ResolutionReadResult> readResolution({
    required String baseUrl,
    required String resolutionId,
  }) async => const ResolutionReadFailure(MatchingErrorCode.invalidResponse);

  @override
  Future<ChoiceResult> choose({
    required String baseUrl,
    required String resolutionId,
    required String? videoId,
  }) async => const ChoiceFailure(MatchingErrorCode.invalidResponse);
}

class _QueuedDownloads implements DownloadsRepository {
  @override
  Future<RequestDownloadResult> requestDownload({
    required String baseUrl,
    required String trackId,
    required String variantKey,
    required String origin,
  }) async => RequestDownloadSuccess(
    RequestDownloadResponse(
      result: DownloadResult.created,
      download: DownloadInfoResponse(
        jobId: 'job-1',
        trackId: trackId,
        state: 'queued',
        bytesDone: null,
        bytesTotal: null,
        percent: null,
        speedBps: null,
        etaS: null,
      ),
    ),
  );

  @override
  Future<CancelDownloadResult> cancelDownload({
    required String baseUrl,
    required String jobId,
  }) async => const CancelDownloadFailure(DownloadsErrorCode.invalidResponse);

  @override
  Future<DownloadListResult> listDownloads({required String baseUrl}) async =>
      const DownloadListFailure(DownloadsErrorCode.invalidResponse);
}

Map<String, dynamic> _catalogRowJson({required String state, String? videoId}) {
  final Map<String, dynamic> row = localTrackRowFixture();
  final Map<String, dynamic> track = Map<String, dynamic>.of(
    row['track'] as Map<String, dynamic>,
  );
  track['availability'] = state == 'available' ? 'available' : 'metadata_only';
  row['track'] = track;
  row['availability'] = state;
  row['available_actions'] = <dynamic>['play', 'download'];
  if (videoId != null) {
    row['video_id'] = videoId;
  }
  return row;
}

ExternalPageResult<Map<String, TrackListItemResponse?>> _lookup(String state) =>
    ExternalPageSuccess<Map<String, TrackListItemResponse?>>(
      <String, TrackListItemResponse?>{
        _catalogVideoId: TrackListItemResponse.fromJson(
          _catalogRowJson(state: state, videoId: _catalogVideoId),
        ),
      },
    );

class _Harness {
  _Harness(this.pages, this.polls);

  final FakeExternalPageRepository pages;
  final List<void Function()> polls;
}

Future<_Harness> _pump(
  WidgetTester tester, {
  String? videoId,
  String rowState = 'not_available',
  ValueNotifier<bool>? isShown,
  void Function(FakeExternalPageRepository pages)? configure,
}) async {
  tester.view.physicalSize = const Size(412, 4000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);

  final FakeExternalPageRepository pages = FakeExternalPageRepository(
    albumResult: ExternalPageSuccess<ExternalAlbumPage>(
      ExternalAlbumPage.fromJson(<String, dynamic>{
        'album': <String, dynamic>{
          'browse_id': _browseId,
          'title': 'Live Album',
          'artists': <dynamic>['AC/DC'],
          'year': 1992,
        },
        'tracks': <dynamic>[_catalogRowJson(state: rowState, videoId: videoId)],
        'external': <String, dynamic>{'status': 'ok'},
      }),
    ),
  );
  configure?.call(pages);
  final ValueNotifier<bool> shown = isShown ?? ValueNotifier<bool>(true);
  final List<void Function()> polls = <void Function()>[];
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
        toastSchedulerProvider.overrideWithValue((_, _) {}),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        downloadTickSchedulerProvider.overrideWithValue((_, _) => () {}),
        albumPollSchedulerProvider.overrideWithValue(
          (Duration _, void Function() onElapsed) => polls.add(onElapsed),
        ),
        librarySavesRepositoryProvider.overrideWithValue(
          FakeLibrarySavesRepository(),
        ),
        sessionControllerProvider.overrideWith(_SessionWithServer.new),
        externalPageRepositoryProvider.overrideWithValue(pages),
        downloadsRepositoryProvider.overrideWithValue(_QueuedDownloads()),
        matchingRepositoryProvider.overrideWithValue(_ResolvedAutoMatching()),
      ],
      child: MaterialApp(
        theme: MeloraTheme.mobile(),
        home: Scaffold(
          body: ValueListenableBuilder<bool>(
            valueListenable: shown,
            builder: (_, bool isOn, _) => isOn
                ? const ExternalAlbumScreen(browseId: _browseId)
                : const SizedBox.shrink(),
          ),
        ),
      ),
    ),
  );
  await tester.pump();
  await tester.pump();
  return _Harness(pages, polls);
}

Future<void> _requestThroughCatalog(WidgetTester tester) async {
  await tester.tap(find.text('Thunderstruck'));
  await tester.pumpAndSettle();
  await tester.tap(find.text(AppStrings.downloadConfirmAction).last);
  await tester.pumpAndSettle();
}

String _chip(int count, Availability availability) =>
    '$count ${AppStrings.availabilityLabel(availability, MeloraShell.mobile)}';

void main() {
  testWidgets('la descarga por el catálogo se sondea y el recuadro se mueve', (
    tester,
  ) async {
    final _Harness harness = await _pump(tester, videoId: _catalogVideoId);
    expect(find.text(_chip(1, Availability.notAvailable)), findsOneWidget);
    harness.pages.lookupResults = [
      _lookup('downloading'),
      _lookup('available'),
    ];

    await _requestThroughCatalog(tester);

    expect(harness.pages.lookupCalls.single, <String>[_catalogVideoId]);
    expect(find.text(_chip(1, Availability.downloading)), findsOneWidget);
    expect(harness.polls.length, 1);

    harness.polls.single();
    await tester.pumpAndSettle();

    expect(harness.pages.lookupCalls.length, 2);
    // Todo disponible: el recuadro de estado desaparece.
    expect(find.text(_chip(1, Availability.downloading)), findsNothing);
    expect(find.text(_chip(1, Availability.notAvailable)), findsNothing);
    // Nada vivo: no se programa otro pulso.
    expect(harness.polls.length, 1);
  });

  testWidgets('abrir la página con una fila descargando consulta y sondea', (
    tester,
  ) async {
    final _Harness harness = await _pump(
      tester,
      videoId: _catalogVideoId,
      rowState: 'downloading',
      configure: (FakeExternalPageRepository pages) =>
          pages.lookupResults = [_lookup('downloading'), _lookup('available')],
    );

    expect(harness.pages.lookupCalls.length, 1);
    expect(harness.polls.length, 1);
    harness.polls.single();
    await tester.pumpAndSettle();
    expect(harness.pages.lookupCalls.length, 2);
    expect(find.text(_chip(1, Availability.downloading)), findsNothing);
  });

  testWidgets('salir y volver a mitad de descarga reanuda el sondeo', (
    tester,
  ) async {
    final ValueNotifier<bool> isShown = ValueNotifier<bool>(true);
    final _Harness harness = await _pump(
      tester,
      videoId: _catalogVideoId,
      rowState: 'downloading',
      isShown: isShown,
      configure: (FakeExternalPageRepository pages) =>
          pages.lookupResults = [_lookup('downloading')],
    );
    expect(harness.pages.lookupCalls.length, 1);

    isShown.value = false;
    await tester.pump();
    isShown.value = true;
    await tester.pump();
    await tester.pump();

    expect(harness.pages.lookupCalls.length, 2);
    expect(harness.polls, isNotEmpty);
  });

  testWidgets('una descarga de una fila que el sondeo trajo al catálogo '
      'dispara una consulta', (tester) async {
    final Map<String, dynamic> otherJson = _catalogRowJson(
      state: 'not_available',
      videoId: _catalogVideoId,
    );
    final Map<String, dynamic> otherTrack = Map<String, dynamic>.of(
      otherJson['track'] as Map<String, dynamic>,
    )..['id'] = 'polled-in-track';
    otherJson['track'] = otherTrack;
    final _Harness harness = await _pump(
      tester,
      videoId: _catalogVideoId,
      rowState: 'downloading',
      configure: (FakeExternalPageRepository pages) => pages.lookupResults = [
        ExternalPageSuccess<Map<String, TrackListItemResponse?>>(
          <String, TrackListItemResponse?>{
            _catalogVideoId: TrackListItemResponse.fromJson(otherJson),
          },
        ),
      ],
    );
    final int callsBefore = harness.pages.lookupCalls.length;

    ProviderScope.containerOf(
      tester.element(find.byType(ExternalAlbumScreen)),
    ).read(catalogDownloadRequestedProvider.notifier).report('polled-in-track');
    await tester.pump();

    expect(harness.pages.lookupCalls.length, callsBefore + 1);
  });

  testWidgets('una consulta que lanza no deja el cerrojo puesto', (
    tester,
  ) async {
    final _Harness harness = await _pump(
      tester,
      videoId: _catalogVideoId,
      rowState: 'downloading',
      configure: (FakeExternalPageRepository pages) {
        pages.lookupThrowsOnCalls = <int>{0};
        pages.lookupResults = [_lookup('downloading')];
      },
    );
    expect(harness.pages.lookupCalls.length, 1);
    // El fallo se informa (FlutterError.reportError), no se traga.
    expect(tester.takeException(), isNotNull);
    // El retroceso tras el error programó otro pulso.
    expect(harness.polls.length, 1);

    harness.polls.single();
    await tester.pumpAndSettle();

    expect(harness.pages.lookupCalls.length, 2);
  });

  testWidgets('una fila del catálogo sin video_id no se sondea', (
    tester,
  ) async {
    final _Harness harness = await _pump(tester);

    await _requestThroughCatalog(tester);

    expect(harness.pages.lookupCalls, isEmpty);
    expect(harness.polls, isEmpty);
  });
}
