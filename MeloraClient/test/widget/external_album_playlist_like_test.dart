// Álbum externo = hijo de la playlist (M10 v2 C1, D-209/D-214): Play y Shuffle
// como en una playlist, tarjeta de estado con el recuento real, Download all
// deshabilitado, y el toque de una fila sin audio por el camino que le toca
// (catálogo: /me/downloads por track_id; proveedor: search-result por video_id).

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/routing/routes.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/downloads_repository.dart';
import 'package:melora_client/data/api/external_download_repository.dart';
import 'package:melora_client/data/api/external_page_repository.dart';
import 'package:melora_client/data/api/search_responses.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/data/api/matching_repository.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/track.dart' show Availability;
import 'package:melora_client/domain/user.dart' show Permission;
import 'package:melora_client/features/search/external_album_screen.dart';
import 'package:melora_client/state/external_page_providers.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/queue_controller.dart';
import 'package:melora_client/state/server_catalog_controller.dart'
    show albumPollSchedulerProvider;
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_external_download_repository.dart';
import '../support/fake_library_saves_repository.dart';
import '../support/search_screen_fixtures.dart';

const String _browseId = 'MPREb_abc';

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

/// Cuenta las llamadas del camino del catálogo (`/me/downloads` y la
/// identificación que lo precede).
class _CatalogPath implements DownloadsRepository, MatchingRepository {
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

Map<String, dynamic> _catalogRow({
  required String id,
  required String title,
  required String availability,
}) {
  final Map<String, dynamic> row = localTrackRowFixture();
  final Map<String, dynamic> track = Map<String, dynamic>.of(
    row['track'] as Map<String, dynamic>,
  );
  track['id'] = id;
  track['title'] = title;
  track['availability'] = availability;
  row['track'] = track;
  row['item_id'] = 'item-$id';
  row['availability'] = availability;
  row['available_actions'] = <dynamic>[];
  return row;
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

class _Harness {
  _Harness(this.container, this.external, this.catalogPath);

  final ProviderContainer container;
  final FakeExternalDownloadRepository external;
  final _CatalogPath catalogPath;

  String? get toast => container.read(toastControllerProvider).message;
  QueueState get queue => container.read(queueControllerProvider);
}

Future<_Harness> _pump(
  WidgetTester tester,
  MeloraShell shell,
  List<Map<String, dynamic>> tracks,
) async {
  tester.view.physicalSize = shell == MeloraShell.desktop
      ? const Size(1440, 4000)
      : const Size(412, 4000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);

  final ExternalPageResult<ExternalAlbumPage> page =
      ExternalPageSuccess<ExternalAlbumPage>(
        ExternalAlbumPage.fromJson(<String, dynamic>{
          'album': <String, dynamic>{
            'browse_id': _browseId,
            'title': 'Live Album',
            'artists': <dynamic>['AC/DC'],
            'year': 1992,
          },
          'tracks': tracks,
          'external': <String, dynamic>{'status': 'ok'},
        }),
      );
  final FakeExternalDownloadRepository external =
      FakeExternalDownloadRepository(acceptedExternalDownload);
  final _CatalogPath catalogPath = _CatalogPath();
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        platformOverrideProvider.overrideWithValue(shell),
        toastSchedulerProvider.overrideWithValue((_, _) {}),
        albumPollSchedulerProvider.overrideWithValue((_, _) {}),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        librarySavesRepositoryProvider.overrideWithValue(
          FakeLibrarySavesRepository(),
        ),
        sessionControllerProvider.overrideWith(_SessionWithServer.new),
        externalDownloadRepositoryProvider.overrideWithValue(external),
        downloadsRepositoryProvider.overrideWithValue(catalogPath),
        matchingRepositoryProvider.overrideWithValue(catalogPath),
        externalAlbumPageProvider.overrideWith(
          (ref, String browseId) async => page,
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
    ProviderScope.containerOf(tester.element(find.byType(Scaffold).first)),
    external,
    catalogPath,
  );
}

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    group('${shell.name}:', () {
      testWidgets('Play y Shuffle están, y Download all sale deshabilitado', (
        tester,
      ) async {
        await _pump(tester, shell, <Map<String, dynamic>>[
          _catalogRow(id: 't-1', title: 'On Server', availability: 'available'),
          _providerRow('vid-9', 'Only On Provider'),
        ]);

        expect(find.text(AppStrings.albumPlay), findsOneWidget);
        expect(find.byIcon(Icons.shuffle_rounded), findsOneWidget);
        expect(find.byIcon(Icons.download_rounded), findsOneWidget);
        expect(
          find.byTooltip(AppStrings.catalogDownloadAllDisabledHint),
          findsOneWidget,
        );
      });

      testWidgets('Play suena sólo lo que tiene audio', (tester) async {
        final _Harness harness =
            await _pump(tester, shell, <Map<String, dynamic>>[
              _catalogRow(
                id: 't-1',
                title: 'On Server',
                availability: 'available',
              ),
              _providerRow('vid-9', 'Only On Provider'),
              _catalogRow(
                id: 't-3',
                title: 'Not Yet',
                availability: 'not_available',
              ),
            ]);

        await tester.tap(find.text(AppStrings.albumPlay));
        await tester.pump();

        expect(harness.queue.trackIds, <String>['t-1']);
        expect(
          harness.queue.playingFromRouteTarget,
          Routes.externalAlbum(_browseId),
        );
        expect(harness.external.videoIds, isEmpty);
        expect(harness.catalogPath.calls, 0);
      });

      testWidgets('Play sin nada en el servidor: aviso, no descarga', (
        tester,
      ) async {
        final _Harness harness =
            await _pump(tester, shell, <Map<String, dynamic>>[
              _providerRow('vid-9', 'Only On Provider'),
              _providerRow('vid-10', 'Also Provider'),
            ]);

        await tester.tap(find.text(AppStrings.albumPlay));
        await tester.pump();

        expect(harness.toast, AppStrings.nothingToPlayYet);
        expect(harness.queue.trackIds, isEmpty);
        expect(harness.external.videoIds, isEmpty);
      });

      testWidgets('la tarjeta cuenta las que están y las que faltan', (
        tester,
      ) async {
        await _pump(tester, shell, <Map<String, dynamic>>[
          _catalogRow(id: 't-1', title: 'On Server', availability: 'available'),
          _providerRow('vid-9', 'Only On Provider'),
          _providerRow('vid-10', 'Also Provider'),
        ]);

        expect(
          find.text(
            '1 ${AppStrings.availabilityLabel(Availability.available, MeloraShell.mobile)}',
          ),
          findsOneWidget,
        );
        expect(
          find.text(
            '2 ${AppStrings.availabilityLabel(Availability.notAvailable, MeloraShell.mobile)}',
          ),
          findsOneWidget,
        );
      });

      testWidgets('con todo en el servidor la tarjeta no sale', (tester) async {
        await _pump(tester, shell, <Map<String, dynamic>>[
          _catalogRow(id: 't-1', title: 'One', availability: 'available'),
          _catalogRow(id: 't-2', title: 'Two', availability: 'available'),
        ]);

        expect(
          find.textContaining(
            AppStrings.availabilityLabel(
              Availability.notAvailable,
              MeloraShell.mobile,
            ),
          ),
          findsNothing,
        );
        expect(find.byIcon(Icons.download_rounded), findsNothing);
      });

      testWidgets(
        'tocar una fila del proveedor pide la descarga por video_id',
        (tester) async {
          final _Harness harness = await _pump(
            tester,
            shell,
            <Map<String, dynamic>>[_providerRow('vid-9', 'Only On Provider')],
          );

          await tester.tap(find.text('Only On Provider'));
          await tester.pumpAndSettle();
          expect(find.text(AppStrings.downloadConfirmTitle), findsOneWidget);
          await tester.tap(find.text(AppStrings.downloadConfirmAction).last);
          await tester.pumpAndSettle();

          expect(harness.external.videoIds, <String>['vid-9']);
          expect(harness.catalogPath.calls, 0);
        },
      );

      testWidgets('tocar una fila del catálogo sin audio va por el catálogo', (
        tester,
      ) async {
        final _Harness harness = await _pump(
          tester,
          shell,
          <Map<String, dynamic>>[
            _catalogRow(
              id: 't-3',
              title: 'Not Yet',
              availability: 'not_available',
            ),
          ],
        );

        await tester.tap(find.text('Not Yet'));
        await tester.pumpAndSettle();
        expect(find.text(AppStrings.downloadConfirmTitle), findsOneWidget);
        await tester.tap(find.text(AppStrings.downloadConfirmAction).last);
        await tester.pumpAndSettle();

        expect(harness.catalogPath.calls, greaterThan(0));
        expect(harness.external.videoIds, isEmpty);
      });
    });
  }
}
