// Botón Download de las filas externas (M7 C6), en las dos shells: llama a
// `POST /me/downloads/search-result` con el `video_id` de la fila, graba la
// búsqueda solo en la pantalla de búsqueda, enseña el mensaje de su código y
// nunca pasa por `handleTrackAction` (ni por identificar, ni por /me/downloads).

import 'dart:async';

import 'package:flutter/material.dart' hide SearchController;
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/downloads_repository.dart';
import 'package:melora_client/data/api/external_download_repository.dart';
import 'package:melora_client/data/api/external_page_repository.dart';
import 'package:melora_client/data/api/matching_repository.dart';
import 'package:melora_client/domain/track.dart' show Availability;
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/user.dart' show Permission;
import 'package:melora_client/features/search/desktop_search_screen.dart';
import 'package:melora_client/features/album/album_screen.dart';
import 'package:melora_client/features/search/search_screen.dart';
import 'package:melora_client/state/download_sync_store.dart';
import 'package:melora_client/data/api/album_repository.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/state/recent_searches_controller.dart';
import 'package:melora_client/state/search_controller.dart';
import 'package:melora_client/state/search_query_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_external_download_repository.dart';
import '../support/fake_album_repository.dart';
import '../support/fake_external_page_repository.dart';
import '../support/fake_library_saves_repository.dart';
import '../support/ytm_album_fixture.dart';
import '../support/realtime_fakes.dart'
    show OpenRealtimeChannel, SnapshotReceivedStore;
import '../support/search_screen_fixtures.dart';
import '../support/stub_recent_searches_controller.dart';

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

/// Cuenta llamadas a las rutas de pista del catálogo: si la fila externa
/// entrara por `handleTrackAction`, alguna de las dos se tocaría.
class _CatalogDownloadPath implements DownloadsRepository, MatchingRepository {
  int calls = 0;

  @override
  Future<RequestDownloadResult> requestDownload({
    required String baseUrl,
    required String trackId,
    required String variantKey,
    required String origin,
  }) async {
    calls++;
    return const RequestDownloadFailure(DownloadsErrorCode.invalidResponse);
  }

  @override
  Future<CancelDownloadResult> cancelDownload({
    required String baseUrl,
    required String jobId,
  }) async {
    calls++;
    return const CancelDownloadFailure(DownloadsErrorCode.invalidResponse);
  }

  @override
  Future<DownloadListResult> listDownloads({required String baseUrl}) async {
    calls++;
    return const DownloadListFailure(DownloadsErrorCode.invalidResponse);
  }

  @override
  Future<ResolutionRequestResult> requestResolution({
    required String baseUrl,
    required String trackId,
  }) async {
    calls++;
    return const ResolutionRequestFailure(MatchingErrorCode.invalidResponse);
  }

  @override
  Future<ResolutionReadResult> readResolution({
    required String baseUrl,
    required String resolutionId,
  }) async {
    calls++;
    return const ResolutionReadFailure(MatchingErrorCode.invalidResponse);
  }

  @override
  Future<ChoiceResult> choose({
    required String baseUrl,
    required String resolutionId,
    required String? videoId,
  }) async {
    calls++;
    return const ChoiceFailure(MatchingErrorCode.invalidResponse);
  }
}

class _Harness {
  _Harness(this.external, this.recent, this.catalogPath);

  final FakeExternalDownloadRepository external;
  final StubRecentSearchesController recent;
  final _CatalogDownloadPath catalogPath;
  late final ProviderContainer container;

  String? get toast => container.read(toastControllerProvider).message;
}

ThemeData _theme(MeloraShell shell) =>
    shell == MeloraShell.desktop ? MeloraTheme.desktop() : MeloraTheme.mobile();

void _size(WidgetTester tester, MeloraShell shell) {
  tester.view.physicalSize = shell == MeloraShell.desktop
      ? const Size(1440, 4000)
      : const Size(412, 4000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
}

Future<_Harness> _pump(
  WidgetTester tester,
  MeloraShell shell, {
  required Widget screen,
  required ExternalDownloadResult result,
  Completer<void>? gate,
  List<Override> extra = const <Override>[],
}) async {
  _size(tester, shell);
  final _Harness harness = _Harness(
    FakeExternalDownloadRepository(result, gate: gate),
    StubRecentSearchesController(),
    _CatalogDownloadPath(),
  );
  final GoRouter router = GoRouter(
    routes: <RouteBase>[
      GoRoute(path: '/', builder: (_, _) => screen),
      GoRoute(
        path: '/:rest(.*)',
        builder: (_, _) => const Scaffold(body: Text('destino')),
      ),
    ],
  );
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        platformOverrideProvider.overrideWithValue(shell),
        toastSchedulerProvider.overrideWithValue((_, _) {}),
        sessionControllerProvider.overrideWith(_SessionWithServer.new),
        externalDownloadRepositoryProvider.overrideWithValue(harness.external),
        downloadsRepositoryProvider.overrideWithValue(harness.catalogPath),
        matchingRepositoryProvider.overrideWithValue(harness.catalogPath),
        recentSearchesControllerProvider.overrideWith(() => harness.recent),
        ...extra,
      ],
      child: MaterialApp.router(theme: _theme(shell), routerConfig: router),
    ),
  );
  await tester.pump();
  await tester.pump();
  harness.container = ProviderScope.containerOf(
    tester.element(find.byType(Router<Object>)),
  );
  return harness;
}

Future<_Harness> _pumpSearch(
  WidgetTester tester,
  MeloraShell shell, {
  required ExternalDownloadResult result,
  Completer<void>? gate,
  List<Override> storeOverrides = const <Override>[],
}) async {
  final bool desktop = shell == MeloraShell.desktop;
  final _Harness harness = await _pump(
    tester,
    shell,
    screen: desktop
        ? const Scaffold(body: DesktopSearchScreen())
        : const SearchScreen(),
    result: result,
    gate: gate,
    extra: [
      searchControllerProvider.overrideWith(
        () => StubSearchController(loadedSearchState(searchResponseFixture())),
      ),
      ...storeOverrides,
    ],
  );
  if (desktop) {
    harness.container.read(searchQueryControllerProvider.notifier).set('acdc');
    await tester.pump();
  } else {
    await tester.enterText(find.byType(TextField), 'acdc');
    await tester.pump();
  }
  return harness;
}

Future<_Harness> _pumpAlbum(
  WidgetTester tester,
  MeloraShell shell, {
  required ExternalDownloadResult result,
}) async {
  final FakeAlbumRepository albums = fakeYtmAlbum(
    browseId: 'MPREb_abc',
    items: <Map<String, dynamic>>[
      <String, dynamic>{
        'video_id': 'vid-9',
        'title': 'Only On Provider',
        'artists': <dynamic>['AC/DC'],
        'album_title': 'Live Album',
        'duration_ms': 200000,
        'explicit': false,
      },
    ],
  );
  final _Harness harness = await _pump(
    tester,
    shell,
    screen: const Scaffold(body: AlbumScreen(albumRef: 'ytm:MPREb_abc')),
    result: result,
    extra: [
      // Con una búsqueda cargada, grabar sería posible: que no ocurra es del botón.
      searchControllerProvider.overrideWith(
        () => StubSearchController(loadedSearchState(searchResponseFixture())),
      ),
      albumRepositoryProvider.overrideWithValue(albums),
      externalPageRepositoryProvider.overrideWithValue(
        FakeExternalPageRepository(),
      ),
      playbackSchedulerProvider.overrideWithValue((_, _) {}),
      librarySavesRepositoryProvider.overrideWithValue(
        FakeLibrarySavesRepository(),
      ),
    ],
  );
  harness.container.read(searchQueryControllerProvider.notifier).set('acdc');
  for (int i = 0; i < 10; i++) {
    await tester.pump(const Duration(milliseconds: 100));
  }
  return harness;
}

final Finder _download = find.text(AppStrings.actionDownload);

/// Almacén con autoridad que ya sabe que la pista de la fila salió como
/// `not_available` (R17-M1).
class _DepartedNotAvailableStore extends SnapshotReceivedStore {
  @override
  DownloadSyncState build() => super.build().copyWith(
    departed: const <String, String>{'external|vid-1': 'not_available'},
  );
}

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    group('${shell.name}:', () {
      testWidgets(
        'búsqueda: Download llama al endpoint con el video_id y graba',
        (tester) async {
          final _Harness harness = await _pumpSearch(
            tester,
            shell,
            result: acceptedExternalDownload,
          );

          expect(_download, findsOneWidget);
          await tester.tap(_download);
          await tester.pump();
          await tester.pump();

          expect(harness.external.videoIds, <String>['vid-1']);
          expect(harness.recent.recorded, <String>['acdc']);
          expect(
            harness.catalogPath.calls,
            0,
            reason: 'nunca handleTrackAction',
          );
          expect(
            harness.toast,
            AppStrings.downloadStartedFor('Thunderstruck (Live) <b>x</b>'),
          );
          expect(_download, findsNothing, reason: 'la fila ya está en marcha');
        },
      );

      testWidgets('búsqueda: el mensaje del código se ve y no es de red', (
        tester,
      ) async {
        final _Harness harness = await _pumpSearch(
          tester,
          shell,
          result: const ExternalDownloadFailure(
            ExternalDownloadErrorCode.videoNotOfficial,
          ),
        );

        await tester.tap(_download);
        await tester.pump();
        await tester.pump();

        expect(harness.toast, AppStrings.externalDownloadNotOfficial);
        expect(_download, findsOneWidget, reason: 'se puede volver a intentar');
      });

      testWidgets('búsqueda: en vuelo la fila no ofrece Download y pide una vez', (
        tester,
      ) async {
        final Completer<void> gate = Completer<void>();
        final _Harness harness = await _pumpSearch(
          tester,
          shell,
          result: acceptedExternalDownload,
          gate: gate,
        );

        await tester.tap(_download);
        await tester.pump();
        // R16-M2: en vuelo la fila se ve «en cola» y ya no ofrece Download.
        expect(_download, findsNothing);
        gate.complete();
        await tester.pump();
        await tester.pump();

        expect(harness.external.videoIds, <String>['vid-1']);
      });

      testWidgets(
        'búsqueda: con el almacén en not_available, en vuelo se ve Queued '
        'y no Download (R17-M1)',
        (tester) async {
          final Completer<void> gate = Completer<void>();
          final _Harness harness = await _pumpSearch(
            tester,
            shell,
            result: acceptedExternalDownload,
            gate: gate,
            storeOverrides: [
              realtimeChannelControllerProvider.overrideWith(
                OpenRealtimeChannel.new,
              ),
              downloadSyncStoreProvider.overrideWith(
                _DepartedNotAvailableStore.new,
              ),
            ],
          );

          await tester.tap(_download);
          await tester.pump();
          expect(
            find.text(AppStrings.availabilityLabel(Availability.queued, shell)),
            findsOneWidget,
          );
          expect(_download, findsNothing);
          gate.complete();
          await tester.pump();
          await tester.pump();
          expect(harness.external.videoIds, <String>['vid-1']);
        },
      );

      testWidgets('página de álbum: Download pide la pista y no graba', (
        tester,
      ) async {
        final _Harness harness = await _pumpAlbum(
          tester,
          shell,
          result: acceptedExternalDownload,
        );

        await tester.tap(_download);
        await tester.pump();
        await tester.pump();

        expect(harness.external.videoIds, <String>['vid-9']);
        expect(harness.recent.recorded, isEmpty);
        expect(harness.catalogPath.calls, 0);
        expect(
          harness.toast,
          AppStrings.downloadStartedFor('Only On Provider'),
        );
      });

      testWidgets('página de álbum: el mensaje del código se ve', (
        tester,
      ) async {
        final _Harness harness = await _pumpAlbum(
          tester,
          shell,
          result: const ExternalDownloadFailure(
            ExternalDownloadErrorCode.dailyCapReached,
          ),
        );

        await tester.tap(_download);
        await tester.pump();
        await tester.pump();

        expect(harness.toast, AppStrings.externalDownloadDailyCap);
        expect(harness.recent.recorded, isEmpty);
      });
    });
  }
}
