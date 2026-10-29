// W-C2 (M20 §5): pantalla de importación de una playlist, con repositorio
// falso. Cada estado, los errores de §1.4/§1.8, «Continue in background» sin
// cancelar, móvil y escritorio, y movimiento reducido.

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/routing/routes.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/catalog_responses.dart';
import 'package:melora_client/data/api/downloads_repository.dart';
import 'package:melora_client/data/api/external_download_repository.dart';
import 'package:melora_client/data/api/matching_repository.dart';
import 'package:melora_client/data/api/matching_responses.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/ui/melora_sheet.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/data/api/spotify_imports_repository.dart' as api;
import 'package:melora_client/domain/server_artwork.dart';
import 'package:melora_client/state/artwork_store.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/domain/spotify_import.dart';
import 'package:melora_client/features/common/desktop_page.dart';
import 'package:melora_client/features/common/page_header.dart';
import 'package:melora_client/features/spotify_import/spotify_import_screen.dart';
import 'package:melora_client/state/import_controller.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/ui/primary_button.dart';
import 'package:melora_client/ui/progress_strip.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../../support/fake_library_saves_repository.dart';
import '../../support/fake_signed_in_session.dart';
import '../../support/fake_spotify_imports_repository.dart';
import '../../support/quiet_downloads_sync.dart';

const String _link = 'https://open.spotify.com/playlist/37i9dQZF1DX4UtSsGT1Sbe';
const String _albumLink =
    'https://open.spotify.com/album/37i9dQZF1DX4UtSsGT1Sbe';
const String _trackLink =
    'https://open.spotify.com/track/37i9dQZF1DX4UtSsGT1Sbe';

api.SpotifyImportResult<api.SpotifyAlbumLinkOutcome> _chooseOutcome() =>
    const api.SpotifyImportSuccess<api.SpotifyAlbumLinkOutcome>(
      api.SpotifyAlbumChoose(<api.SpotifyAlbumCandidate>[
        api.SpotifyAlbumCandidate(
          browseId: 'MPREb_A',
          title: 'Album A',
          artists: <String>['Artist One'],
          year: 2019,
          trackCount: 10,
          artwork: ServerArtwork(
            artworkId: 'art-a',
            state: ServerArtworkState.available,
          ),
        ),
        api.SpotifyAlbumCandidate(
          browseId: 'MPREb_B',
          title: 'Album B',
          artists: <String>['Artist Two'],
        ),
      ]),
    );

Future<_Harness> _openAlbum(
  WidgetTester tester, {
  required api.SpotifyImportResult<api.SpotifyAlbumLinkOutcome>? outcome,
  MeloraShell shell = MeloraShell.mobile,
}) {
  final FakeSpotifyImportsRepository repository =
      FakeSpotifyImportsRepository();
  if (outcome != null) {
    repository.onLinkAlbum = (_) async => outcome;
  }
  return _open(tester, shell: shell, url: _albumLink, repository: repository);
}

class _Manual {
  final List<void Function()> pending = <void Function()>[];

  void schedule(Duration delay, void Function() onElapsed) =>
      pending.add(onElapsed);

  Future<void> elapse(WidgetTester tester) async {
    final List<void Function()> due = List<void Function()>.of(pending);
    pending.clear();
    for (final void Function() callback in due) {
      callback();
    }
    await _settle(tester);
  }
}

/// Las barras indeterminadas animan sin fin: nunca `pumpAndSettle`.
Future<void> _settle(WidgetTester tester) async {
  for (int i = 0; i < 4; i++) {
    await tester.pump(const Duration(milliseconds: 150));
  }
}

class _Harness {
  _Harness(this.container, this.repository, this.timer, this.saves);

  final ProviderContainer container;
  final FakeSpotifyImportsRepository repository;
  final _Manual timer;
  final FakeLibrarySavesRepository saves;
}

Future<_Harness> _open(
  WidgetTester tester, {
  MeloraShell shell = MeloraShell.mobile,
  String? url = _link,
  FakeSpotifyImportsRepository? repository,
  bool disableAnimations = false,
  List<Override> extraOverrides = const <Override>[],
}) async {
  final FakeLibrarySavesRepository saves = FakeLibrarySavesRepository();
  final bool isMobile = shell == MeloraShell.mobile;
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = isMobile
      ? const Size(412, 2400)
      : const Size(1440, 2400);
  addTearDown(tester.view.reset);

  final FakeSpotifyImportsRepository fake =
      repository ?? FakeSpotifyImportsRepository();
  final _Manual timer = _Manual();
  final ProviderContainer container = ProviderContainer(
    overrides: [
      platformOverrideProvider.overrideWithValue(shell),
      sessionControllerProvider.overrideWith(FakeSignedInSession.new),
      api.spotifyImportsRepositoryProvider.overrideWithValue(fake),
      importSchedulerProvider.overrideWithValue(timer.schedule),
      librarySavesRepositoryProvider.overrideWithValue(saves),
      toastSchedulerProvider.overrideWithValue((_, _) {}),
      ...extraOverrides,
    ],
  );
  addTearDown(container.dispose);

  final GoRouter router = GoRouter(
    routes: <RouteBase>[
      GoRoute(
        path: '/',
        builder: (_, _) => const Scaffold(body: Text('HOME')),
      ),
      GoRoute(
        path: Routes.library,
        builder: (_, _) => const Scaffold(body: Text('LIBRARY')),
      ),
      GoRoute(
        path: Routes.importSpotify,
        builder: (_, _) => SpotifyImportScreen(initialUrl: url),
      ),
      GoRoute(
        path: Routes.playlistPattern,
        builder: (_, GoRouterState state) =>
            Scaffold(body: Text('PLAYLIST ${state.pathParameters['id']}')),
      ),
      GoRoute(
        path: Routes.albumPagePattern,
        builder: (_, GoRouterState state) =>
            Scaffold(body: Text('ALBUM ${state.pathParameters['ref']}')),
      ),
    ],
  );
  addTearDown(router.dispose);

  await tester.pumpWidget(
    UncontrolledProviderScope(
      container: container,
      child: MaterialApp.router(
        theme: isMobile ? MeloraTheme.mobile() : MeloraTheme.desktop(),
        routerConfig: router,
        builder: (BuildContext context, Widget? child) => MediaQuery(
          data: MediaQuery.of(
            context,
          ).copyWith(disableAnimations: disableAnimations),
          child: Material(child: child!),
        ),
      ),
    ),
  );
  unawaited(router.push<void>(Routes.importSpotify));
  await tester.pump(const Duration(milliseconds: 500));
  await _settle(tester);
  return _Harness(container, fake, timer, saves);
}

FakeSpotifyImportsRepository _repoWith({
  api.SpotifyImportPreview? preview,
  api.SpotifyImport? created,
}) {
  final FakeSpotifyImportsRepository repository =
      FakeSpotifyImportsRepository();
  repository.onPreview = (_) async =>
      api.SpotifyImportSuccess(preview ?? samplePreview());
  if (created != null) {
    repository.onCreate =
        ({required url, required download, required allowDuplicate}) async =>
            api.SpotifyImportSuccess(created);
  }
  return repository;
}

api.SpotifyImportPreview _alreadyImportedPreview() => samplePreview(
  alreadyImported: <api.AlreadyImportedPlaylist>[
    api.AlreadyImportedPlaylist(
      playlistId: 'p1',
      name: 'Mi copia',
      importedAt: DateTime.utc(2026, 10, 1),
    ),
  ],
);

PrimaryButton _buttonLabelled(WidgetTester tester, String label) {
  return tester.widget<PrimaryButton>(
    find.ancestor(of: find.text(label), matching: find.byType(PrimaryButton)),
  );
}

Future<void> _tap(WidgetTester tester, String label) async {
  await tester.tap(find.text(label));
  await _settle(tester);
}

Future<void> _tapAndNavigate(WidgetTester tester, String label) async {
  await tester.tap(find.text(label));
  await tester.pump(const Duration(milliseconds: 500));
  await _settle(tester);
}

SpotifyImportState _state(_Harness h) =>
    h.container.read(importControllerProvider);

void main() {
  group('móvil', () {
    testWidgets('cargando: texto concreto y barra indeterminada que se mueve', (
      WidgetTester tester,
    ) async {
      await _open(tester);
      expect(find.text(AppStrings.spotifyImportReading), findsOneWidget);
      expect(find.byType(IndeterminateProgressStrip), findsOneWidget);
      expect(tester.hasRunningAnimations, isTrue);
    });

    testWidgets('vista previa normal: nombre, canciones, muestra y casilla', (
      WidgetTester tester,
    ) async {
      final _Harness h = await _open(tester, repository: _repoWith());
      expect(find.text('All Out 80s'), findsOneWidget);
      expect(find.text('by Spotify'), findsOneWidget);
      expect(find.text('150 songs'), findsOneWidget);
      expect(find.text('Take On Me'), findsOneWidget);
      expect(
        find.text(AppStrings.spotifyImportDownloadMissing),
        findsOneWidget,
      );
      expect(find.text(AppStrings.spotifyImportMixTitle), findsNothing);
      expect(find.text(AppStrings.spotifyImportSkippedTitle), findsNothing);
      expect(_state(h).download, isTrue);

      await _tap(tester, AppStrings.spotifyImportDownloadMissing);
      expect(_state(h).download, isFalse, reason: 'la casilla se desmarca');
    });

    testWidgets('mix personalizado: avisa y deja importar', (
      WidgetTester tester,
    ) async {
      await _open(
        tester,
        repository: _repoWith(preview: samplePreview(isPersonalizedMix: true)),
      );
      expect(find.text(AppStrings.spotifyImportMixTitle), findsOneWidget);
      expect(find.text(AppStrings.spotifyImportMixMessage), findsOneWidget);
      expect(
        _buttonLabelled(tester, AppStrings.spotifyImportConfirm).onPressed,
        isNotNull,
      );
    });

    testWidgets('locales y episodios: aviso con el recuento', (
      WidgetTester tester,
    ) async {
      await _open(
        tester,
        repository: _repoWith(
          preview: samplePreview(skippedLocal: 3, skippedEpisode: 2),
        ),
      );
      expect(find.text(AppStrings.spotifyImportSkippedTitle), findsOneWidget);
      expect(
        find.textContaining('At least 3 local files and 2 episodes'),
        findsOneWidget,
      );
    });

    testWidgets('sin permiso de descarga: casilla desactivada y explicada', (
      WidgetTester tester,
    ) async {
      final _Harness h = await _open(
        tester,
        repository: _repoWith(preview: samplePreview(canDownload: false)),
      );
      expect(
        find.text(AppStrings.spotifyImportDownloadForbidden),
        findsOneWidget,
      );
      expect(_state(h).download, isFalse);
      await _tap(tester, AppStrings.spotifyImportDownloadMissing);
      expect(_state(h).download, isFalse);

      await _tap(tester, AppStrings.spotifyImportConfirm);
      expect(h.repository.lastDownload, isFalse);
    });

    testWidgets('Import responde al instante con «Starting…» deshabilitado', (
      WidgetTester tester,
    ) async {
      final _Harness h = await _open(tester, repository: _repoWith());
      await tester.tap(find.text(AppStrings.spotifyImportConfirm));
      await tester.pump(const Duration(milliseconds: 50));
      expect(find.text(AppStrings.spotifyImportStarting), findsOneWidget);
      expect(find.text(AppStrings.spotifyImportConfirm), findsNothing);
      expect(
        _buttonLabelled(tester, AppStrings.spotifyImportStarting).onPressed,
        isNull,
      );
      expect(h.repository.calls, contains('create'));
    });

    testWidgets('si el POST falla vuelve a la vista previa con el error', (
      WidgetTester tester,
    ) async {
      final FakeSpotifyImportsRepository repository = _repoWith();
      repository.onCreate =
          ({required url, required download, required allowDuplicate}) async =>
              const api.SpotifyImportFailureResult(
                api.SpotifyImportErrorCode.tooManyActive,
              );
      await _open(tester, repository: repository);
      await _tap(tester, AppStrings.spotifyImportConfirm);
      expect(find.text(AppStrings.spotifyImportTooManyActive), findsOneWidget);
      expect(find.text(AppStrings.spotifyImportConfirm), findsOneWidget);
      expect(find.text('All Out 80s'), findsOneWidget);
    });

    testWidgets('progreso: leyendo (indeterminado) y luego buscando (cifras)', (
      WidgetTester tester,
    ) async {
      final _Harness h = await _open(
        tester,
        repository: _repoWith(created: sampleJob()),
      );
      await _tap(tester, AppStrings.spotifyImportConfirm);
      expect(find.text(AppStrings.spotifyImportReading), findsOneWidget);
      expect(find.byType(IndeterminateProgressStrip), findsOneWidget);
      expect(
        find.text(AppStrings.spotifyImportContinueInBackground),
        findsOneWidget,
      );

      h.repository.onGet = (_) async => api.SpotifyImportSuccess(
        sampleJob(
          state: api.SpotifyImportState.resolving,
          counts: const api.SpotifyImportCounts(
            total: 150,
            matched: 40,
            needsPick: 3,
            notFound: 2,
          ),
        ),
      );
      await h.timer.elapse(tester);
      expect(find.text('Finding songs · 45 of 150'), findsOneWidget);
      expect(find.byType(ProgressStrip), findsOneWidget);
      expect(find.byType(IndeterminateProgressStrip), findsNothing);
      expect(
        find.text(AppStrings.spotifyImportNeedsPick.toUpperCase()),
        findsOneWidget,
      );
    });

    testWidgets(
      'Continue in background cierra la pantalla y no cancela la importación',
      (WidgetTester tester) async {
        final _Harness h = await _open(
          tester,
          repository: _repoWith(created: sampleJob()),
        );
        await _tap(tester, AppStrings.spotifyImportConfirm);
        await _tapAndNavigate(
          tester,
          AppStrings.spotifyImportContinueInBackground,
        );

        expect(find.byType(SpotifyImportScreen), findsNothing);
        expect(find.text('HOME'), findsOneWidget);
        expect(
          _state(h).activeImportId,
          'imp-1',
          reason: 'la importación sigue viva: su id se conserva',
        );
        // Desde CF2 `ImportSync` la sigue (recuperación y respaldo); lo que no
        // debe pasar es que el controlador reabra su propio sondeo.
        await h.timer.elapse(tester);
        final int getsBefore = h.repository.calls
            .where((String c) => c == 'get')
            .length;
        await h.timer.elapse(tester);
        expect(
          h.repository.calls.where((String c) => c == 'get').length,
          lessThanOrEqualTo(getsBefore + 1),
          reason: 'una cadena (la de ImportSync), no dos',
        );
        expect(_state(h).phase, SpotifyImportPhase.idle);
      },
    );

    testWidgets('terminado con pendientes: Open playlist y Review picks', (
      WidgetTester tester,
    ) async {
      final _Harness h = await _open(
        tester,
        repository: _repoWith(created: sampleJob()),
      );
      await _tap(tester, AppStrings.spotifyImportConfirm);
      h.repository.onGet = (_) async => api.SpotifyImportSuccess(
        sampleJob(
          state: api.SpotifyImportState.finished,
          playlistId: 'p9',
          counts: const api.SpotifyImportCounts(
            total: 150,
            matched: 140,
            needsPick: 2,
          ),
        ),
      );
      await h.timer.elapse(tester);
      expect(find.text(AppStrings.spotifyImportDone), findsOneWidget);
      expect(find.text(AppStrings.spotifyImportOpenPlaylist), findsOneWidget);
      expect(find.text('Review 2 picks'), findsOneWidget);

      await _tapAndNavigate(tester, 'Review 2 picks');
      expect(find.text('PLAYLIST p9'), findsOneWidget);
    });

    testWidgets('terminado sin pendientes: sólo Open playlist', (
      WidgetTester tester,
    ) async {
      final _Harness h = await _open(
        tester,
        repository: _repoWith(created: sampleJob()),
      );
      await _tap(tester, AppStrings.spotifyImportConfirm);
      h.repository.onGet = (_) async => api.SpotifyImportSuccess(
        sampleJob(
          state: api.SpotifyImportState.finished,
          playlistId: 'p9',
          counts: const api.SpotifyImportCounts(total: 150, matched: 150),
        ),
      );
      await h.timer.elapse(tester);
      expect(find.text(AppStrings.spotifyImportOpenPlaylist), findsOneWidget);
      expect(find.textContaining('Review'), findsNothing);
      expect(find.byType(IndeterminateProgressStrip), findsNothing);

      await _tapAndNavigate(tester, AppStrings.spotifyImportOpenPlaylist);
      expect(find.text('PLAYLIST p9'), findsOneWidget);
    });

    testWidgets('ya importada: abrir la existente', (
      WidgetTester tester,
    ) async {
      final FakeSpotifyImportsRepository repository = _repoWith(
        preview: _alreadyImportedPreview(),
      );
      await _open(tester, repository: repository);
      expect(find.text(AppStrings.spotifyImportAlreadyTitle), findsOneWidget);

      await _tap(tester, AppStrings.spotifyImportConfirm);
      expect(
        find.text(AppStrings.spotifyImportAlreadySheetTitle),
        findsOneWidget,
      );
      expect(find.text('Mi copia'), findsOneWidget);
      await _tapAndNavigate(tester, AppStrings.spotifyImportOpenIt);
      expect(find.text('PLAYLIST p1'), findsOneWidget);
      expect(repository.calls, isNot(contains('create')));
    });

    testWidgets('ya importada: importar otra copia manda allow_duplicate', (
      WidgetTester tester,
    ) async {
      final FakeSpotifyImportsRepository repository = _repoWith(
        preview: _alreadyImportedPreview(),
        created: sampleJob(),
      );
      await _open(tester, repository: repository);
      await _tap(tester, AppStrings.spotifyImportConfirm);
      await _tap(tester, AppStrings.spotifyImportAnotherCopy);
      expect(repository.lastAllowDuplicate, isTrue);
      expect(find.text(AppStrings.spotifyImportReading), findsOneWidget);
    });

    testWidgets('enlace de canción: espera rotulada y pide linkTrack', (
      WidgetTester tester,
    ) async {
      final _Harness h = await _open(tester, url: _trackLink);
      expect(find.text(AppStrings.spotifyImportFindingTrack), findsOneWidget);
      expect(h.repository.calls, <String>['linkTrack']);
    });

    testWidgets('movimiento reducido: la barra queda quieta con su texto', (
      WidgetTester tester,
    ) async {
      await _open(tester, disableAnimations: true);
      expect(find.text(AppStrings.spotifyImportReading), findsOneWidget);
      expect(find.byType(IndeterminateProgressStrip), findsOneWidget);
      expect(tester.hasRunningAnimations, isFalse);
    });
  });

  group('errores de la vista previa (§1.8)', () {
    final Map<api.SpotifyImportErrorCode, String> cases =
        <api.SpotifyImportErrorCode, String>{
          api.SpotifyImportErrorCode.notFound:
              AppStrings.spotifyImportNotFoundMessage,
          api.SpotifyImportErrorCode.unavailable:
              AppStrings.spotifyImportUnavailable,
          api.SpotifyImportErrorCode.rateLimited:
              AppStrings.spotifyImportRateLimited,
          api.SpotifyImportErrorCode.upstreamTimeout:
              AppStrings.spotifyImportUpstreamTimeout,
          api.SpotifyImportErrorCode.tooManyRequests:
              AppStrings.spotifyImportTooManyRequests,
          api.SpotifyImportErrorCode.urlUnsupported:
              AppStrings.spotifyImportUrlInvalid,
          api.SpotifyImportErrorCode.network: AppStrings.spotifyImportNetwork,
        };
    for (final MapEntry<api.SpotifyImportErrorCode, String> entry
        in cases.entries) {
      testWidgets('${entry.key.name}: texto persistente y Try again', (
        WidgetTester tester,
      ) async {
        final FakeSpotifyImportsRepository repository =
            FakeSpotifyImportsRepository();
        repository.onPreview = (_) async =>
            api.SpotifyImportFailureResult(entry.key);
        await _open(tester, repository: repository);
        expect(find.text(entry.value), findsOneWidget);
        expect(find.text(AppStrings.spotifyImportTryAgain), findsOneWidget);
        expect(find.text(AppStrings.spotifyImportConfirm), findsNothing);
      });
    }

    testWidgets('Try again vuelve a pedir la vista previa', (
      WidgetTester tester,
    ) async {
      final FakeSpotifyImportsRepository repository =
          FakeSpotifyImportsRepository();
      repository.onPreview = (_) async => const api.SpotifyImportFailureResult(
        api.SpotifyImportErrorCode.upstreamTimeout,
      );
      await _open(tester, repository: repository);
      repository.onPreview = (_) async =>
          api.SpotifyImportSuccess(samplePreview());
      await _tap(tester, AppStrings.spotifyImportTryAgain);
      expect(
        repository.calls.where((String c) => c == 'preview'),
        hasLength(2),
      );
      expect(find.text(AppStrings.spotifyImportConfirm), findsOneWidget);
    });
  });

  group('errores de la importación (§1.4)', () {
    final Map<api.SpotifyImportFailure, String>
    cases = <api.SpotifyImportFailure, String>{
      api.SpotifyImportFailure.notFound:
          AppStrings.spotifyImportNotFoundMessage,
      api.SpotifyImportFailure.unavailable: AppStrings.spotifyImportUnavailable,
      api.SpotifyImportFailure.providerChanged:
          AppStrings.spotifyImportUnavailable,
      api.SpotifyImportFailure.incomplete: AppStrings.spotifyImportIncomplete,
      api.SpotifyImportFailure.rateLimited: AppStrings.spotifyImportRateLimited,
      api.SpotifyImportFailure.upstreamTimeout:
          AppStrings.spotifyImportUpstreamTimeout,
      api.SpotifyImportFailure.tooLarge: AppStrings.spotifyImportTooLarge,
      api.SpotifyImportFailure.interrupted: AppStrings.spotifyImportInterrupted,
    };
    for (final MapEntry<api.SpotifyImportFailure, String> entry
        in cases.entries) {
      testWidgets('${entry.key.name}: texto persistente y Try again', (
        WidgetTester tester,
      ) async {
        final _Harness h = await _open(
          tester,
          repository: _repoWith(created: sampleJob()),
        );
        await _tap(tester, AppStrings.spotifyImportConfirm);
        h.repository.onGet = (_) async => api.SpotifyImportSuccess(
          sampleJob(state: api.SpotifyImportState.failed, failure: entry.key),
        );
        await h.timer.elapse(tester);
        expect(find.text(entry.value), findsOneWidget);
        expect(find.text(AppStrings.spotifyImportTryAgain), findsOneWidget);
        expect(find.text(AppStrings.spotifyImportOpenPlaylist), findsNothing);
      });
    }
  });

  group('enlace de álbum (§1.6, §4.5)', () {
    testWidgets('espera rotulada y con barra, no parece una pausa', (
      WidgetTester tester,
    ) async {
      final _Harness h = await _openAlbum(tester, outcome: null);
      expect(find.text(AppStrings.spotifyImportFindingAlbum), findsOneWidget);
      expect(find.byType(IndeterminateProgressStrip), findsOneWidget);
      expect(h.repository.calls, <String>['linkAlbum']);
    });

    testWidgets('saved: abre la página del álbum con el aviso', (
      WidgetTester tester,
    ) async {
      final _Harness h = await _openAlbum(
        tester,
        outcome: const api.SpotifyImportSuccess<api.SpotifyAlbumLinkOutcome>(
          api.SpotifyAlbumSaved('ytm:MPREb_1'),
        ),
      );
      await tester.pump(const Duration(milliseconds: 500));
      await _settle(tester);
      expect(find.text('ALBUM ytm:MPREb_1'), findsOneWidget);
      expect(
        h.container.read(toastControllerProvider).message,
        AppStrings.spotifyImportAlbumSaved,
      );
      expect(_state(h).phase, SpotifyImportPhase.idle);
    });

    testWidgets('choose: candidatas con título, artistas y año', (
      WidgetTester tester,
    ) async {
      final _Harness h = await _openAlbum(tester, outcome: _chooseOutcome());
      expect(
        find.text(AppStrings.spotifyImportChooseAlbumTitle),
        findsOneWidget,
      );
      expect(find.text('Album A'), findsOneWidget);
      expect(find.text('Artist One · 2019 · 10 songs'), findsOneWidget);
      expect(find.text('Album B'), findsOneWidget);
      expect(find.text('Artist Two'), findsOneWidget);
      expect(h.saves.calls, isEmpty, reason: 'nada se guarda sin elegir');
    });

    testWidgets('choose: las carátulas se funden en el almacén', (
      WidgetTester tester,
    ) async {
      final _Harness h = await _openAlbum(tester, outcome: _chooseOutcome());
      expect(
        h.container.read(artworkStoreProvider.notifier).lookup('art-a'),
        isNotNull,
      );
    });

    testWidgets('choose: tocar una candidata la guarda y abre su página', (
      WidgetTester tester,
    ) async {
      final _Harness h = await _openAlbum(tester, outcome: _chooseOutcome());
      await _tapAndNavigate(tester, 'Album B');
      expect(h.saves.calls, contains('saveExternalAlbum:MPREb_B'));
      expect(h.saves.calls, isNot(contains('saveExternalAlbum:MPREb_A')));
      expect(find.text('ALBUM ytm:MPREb_B'), findsOneWidget);
      expect(
        h.container.read(toastControllerProvider).message,
        AppStrings.spotifyImportAlbumSaved,
      );
    });

    testWidgets(
      'choose: la fila elegida dice Saving… y las demás no responden',
      (WidgetTester tester) async {
        final Completer<void> gate = Completer<void>();
        final _Harness h = await _openAlbum(tester, outcome: _chooseOutcome());
        h.saves.writeGate = gate.future;
        await _tap(tester, 'Album A');
        expect(find.text(AppStrings.spotifyImportSavingAlbum), findsOneWidget);
        await _tap(tester, 'Album B');
        expect(
          h.saves.calls.where((c) => c.startsWith('saveExternalAlbum')),
          <String>['saveExternalAlbum:MPREb_A'],
        );
        gate.complete();
        await tester.pump(const Duration(milliseconds: 500));
        await _settle(tester);
        expect(find.text('ALBUM ytm:MPREb_A'), findsOneWidget);
      },
    );

    testWidgets('choose: si guardar falla, la lista se queda con el error', (
      WidgetTester tester,
    ) async {
      final _Harness h = await _openAlbum(tester, outcome: _chooseOutcome());
      h.saves.scriptedWriteOutcomes.add(
        LibrarySavesErrorCode.providerUnavailable,
      );
      await _tap(tester, 'Album B');
      expect(
        find.text(AppStrings.spotifyImportProviderUnavailable),
        findsOneWidget,
      );
      expect(find.text('Album A'), findsOneWidget);
      expect(find.text(AppStrings.spotifyImportSavingAlbum), findsNothing);

      // Reintentar es tocar otra vez, y esta vez sale.
      await _tapAndNavigate(tester, 'Album B');
      expect(find.text('ALBUM ytm:MPREb_B'), findsOneWidget);
    });

    testWidgets('sin candidatas: mensaje claro y Try again vuelve a buscar', (
      WidgetTester tester,
    ) async {
      final _Harness h = await _openAlbum(
        tester,
        outcome:
            const api.SpotifyImportFailureResult<api.SpotifyAlbumLinkOutcome>(
              api.SpotifyImportErrorCode.albumNotFound,
            ),
      );
      expect(find.text(AppStrings.spotifyImportAlbumNotFound), findsOneWidget);
      await _tap(tester, AppStrings.spotifyImportTryAgain);
      expect(h.repository.calls, <String>['linkAlbum', 'linkAlbum']);
    });

    final Map<api.SpotifyImportErrorCode, String> errors =
        <api.SpotifyImportErrorCode, String>{
          api.SpotifyImportErrorCode.providerRateLimited:
              AppStrings.spotifyImportProviderRateLimited,
          api.SpotifyImportErrorCode.providerUnavailable:
              AppStrings.spotifyImportProviderUnavailable,
          api.SpotifyImportErrorCode.albumNotImportable:
              AppStrings.albumNotImportable,
          api.SpotifyImportErrorCode.albumImportCapReached:
              AppStrings.albumImportCapReached,
          api.SpotifyImportErrorCode.unavailable:
              AppStrings.spotifyImportUnavailable,
          api.SpotifyImportErrorCode.network: AppStrings.spotifyImportNetwork,
        };
    for (final MapEntry<api.SpotifyImportErrorCode, String> entry
        in errors.entries) {
      testWidgets('${entry.key.name}: su texto y Try again', (
        WidgetTester tester,
      ) async {
        await _openAlbum(
          tester,
          outcome: api.SpotifyImportFailureResult<api.SpotifyAlbumLinkOutcome>(
            entry.key,
          ),
        );
        expect(find.text(entry.value), findsOneWidget);
        expect(find.text(AppStrings.spotifyImportTryAgain), findsOneWidget);
      });
    }

    testWidgets('escritorio: choose guarda y abre', (
      WidgetTester tester,
    ) async {
      final _Harness h = await _openAlbum(
        tester,
        shell: MeloraShell.desktop,
        outcome: _chooseOutcome(),
      );
      expect(find.byType(DesktopColumnPage), findsOneWidget);
      await _tapAndNavigate(tester, 'Album A');
      expect(h.saves.calls, contains('saveExternalAlbum:MPREb_A'));
      expect(find.text('ALBUM ytm:MPREb_A'), findsOneWidget);
    });
  });

  group('escritorio', () {
    testWidgets('monta la columna de escritorio, sin cabecera móvil', (
      WidgetTester tester,
    ) async {
      await _open(tester, shell: MeloraShell.desktop, repository: _repoWith());
      expect(find.byType(DesktopColumnPage), findsOneWidget);
      expect(find.byType(PageHeader), findsNothing);
      expect(find.text('All Out 80s'), findsOneWidget);
      final Iterable<PrimaryButton> buttons = tester.widgetList<PrimaryButton>(
        find.byType(PrimaryButton),
      );
      expect(buttons, isNotEmpty);
      for (final PrimaryButton button in buttons) {
        expect(button.shell, MeloraShell.desktop);
      }
    });

    testWidgets('segundo plano desde escritorio no cancela', (
      WidgetTester tester,
    ) async {
      final _Harness h = await _open(
        tester,
        shell: MeloraShell.desktop,
        repository: _repoWith(created: sampleJob()),
      );
      await _tap(tester, AppStrings.spotifyImportConfirm);
      await _tapAndNavigate(
        tester,
        AppStrings.spotifyImportContinueInBackground,
      );
      expect(find.byType(SpotifyImportScreen), findsNothing);
      expect(_state(h).activeImportId, 'imp-1');
    });

    testWidgets('terminado en escritorio: Open playlist', (
      WidgetTester tester,
    ) async {
      final _Harness h = await _open(
        tester,
        shell: MeloraShell.desktop,
        repository: _repoWith(created: sampleJob()),
      );
      await _tap(tester, AppStrings.spotifyImportConfirm);
      h.repository.onGet = (_) async => api.SpotifyImportSuccess(
        sampleJob(
          state: api.SpotifyImportState.finished,
          playlistId: 'p9',
          counts: const api.SpotifyImportCounts(total: 10, matched: 10),
        ),
      );
      await h.timer.elapse(tester);
      await _tapAndNavigate(tester, AppStrings.spotifyImportOpenPlaylist);
      expect(find.text('PLAYLIST p9'), findsOneWidget);
    });

    testWidgets('ya importada abre el diálogo de escritorio', (
      WidgetTester tester,
    ) async {
      await _open(
        tester,
        shell: MeloraShell.desktop,
        repository: _repoWith(preview: _alreadyImportedPreview()),
      );
      await _tap(tester, AppStrings.spotifyImportConfirm);
      expect(find.text(AppStrings.spotifyImportOpenIt), findsOneWidget);
      expect(find.text(AppStrings.spotifyImportAnotherCopy), findsOneWidget);
    });
  });

  group('enlace de canción (§1.7, §4.5)', () {
    Future<_Harness> openTrack(
      WidgetTester tester, {
      required _TrackSpies spies,
      required api.SpotifyImportResult<api.SpotifyTrackLinkOutcome> Function()
      first,
      api.SpotifyImportResult<api.SpotifyTrackLinkOutcome> Function()? second,
      MeloraShell shell = MeloraShell.mobile,
    }) {
      final FakeSpotifyImportsRepository repository =
          FakeSpotifyImportsRepository();
      int calls = 0;
      repository.onLinkTrack = (_) async {
        calls++;
        return (calls == 1 || second == null) ? first() : second();
      };
      return _open(
        tester,
        shell: shell,
        url: _trackLink,
        repository: repository,
        extraOverrides: spies.overrides,
      );
    }

    api.SpotifyImportResult<api.SpotifyTrackLinkOutcome> open() =>
        api.SpotifyImportSuccess<api.SpotifyTrackLinkOutcome>(
          api.SpotifyTrackOpen(_foundRow()),
        );

    api.SpotifyImportResult<api.SpotifyTrackLinkOutcome> pick() =>
        const api.SpotifyImportSuccess<api.SpotifyTrackLinkOutcome>(
          api.SpotifyTrackPick('res-9'),
        );

    testWidgets('open: enseña la fila con sus acciones y no descarga nada', (
      WidgetTester tester,
    ) async {
      final _TrackSpies spies = _TrackSpies();
      final _Harness h = await openTrack(tester, spies: spies, first: open);
      expect(find.text(AppStrings.spotifyImportTrackFoundTitle), findsWidgets);
      expect(find.text('Take On Me'), findsOneWidget);
      expect(_state(h).phase, SpotifyImportPhase.trackFound);
      expect(h.repository.calls, <String>['linkTrack']);
      expect(spies.matching.requests, 0, reason: 'abrir no identifica');
      expect(spies.downloadCalls, isEmpty, reason: 'abrir no descarga');
    });

    testWidgets(
      'pick: abre la hoja con su resolution_id y, al elegir, la pista',
      (WidgetTester tester) async {
        final _TrackSpies spies = _TrackSpies();
        final _Harness h = await openTrack(
          tester,
          spies: spies,
          first: pick,
          second: open,
        );
        expect(spies.matching.readIds, <String>['res-9']);
        await _tap(tester, 'Take On Me (Live)');
        await tester.pump(const Duration(milliseconds: 500));
        await _settle(tester);
        expect(spies.matching.chosen, <String?>['vid-live']);
        expect(
          h.container.read(toastControllerProvider).message,
          AppStrings.needsPickChosenByServer,
          reason: 'el enlace de canción no descarga y no es un fallo',
        );
        expect(spies.downloadCalls, isEmpty);
        expect(find.text('Take On Me'), findsOneWidget);
        expect(_state(h).phase, SpotifyImportPhase.trackFound);
        expect(h.repository.calls, <String>['linkTrack', 'linkTrack']);
      },
    );

    testWidgets('pick: si se cierra la hoja sin elegir, se puede reabrir', (
      WidgetTester tester,
    ) async {
      final _TrackSpies spies = _TrackSpies();
      final _Harness h = await openTrack(tester, spies: spies, first: pick);
      closeMeloraSheet(tester.element(find.byType(SpotifyImportScreen)));
      await tester.pump(const Duration(milliseconds: 500));
      await _settle(tester);
      expect(_state(h).phase, SpotifyImportPhase.pickTrack);
      expect(find.text(AppStrings.spotifyImportChooseVersion), findsOneWidget);
      await _tap(tester, AppStrings.spotifyImportChooseVersion);
      expect(spies.matching.readIds, <String>['res-9', 'res-9']);
    });

    final Map<api.SpotifyImportErrorCode, String> errors =
        <api.SpotifyImportErrorCode, String>{
          api.SpotifyImportErrorCode.trackNotFound:
              AppStrings.spotifyImportTrackNotFound,
          api.SpotifyImportErrorCode.dailyLimit:
              AppStrings.spotifyImportDailyLimit,
          api.SpotifyImportErrorCode.providerRateLimited:
              AppStrings.spotifyImportProviderRateLimited,
          api.SpotifyImportErrorCode.providerUnavailable:
              AppStrings.spotifyImportProviderUnavailable,
          api.SpotifyImportErrorCode.network: AppStrings.spotifyImportNetwork,
        };
    for (final MapEntry<api.SpotifyImportErrorCode, String> entry
        in errors.entries) {
      testWidgets('${entry.key.name}: su texto y Try again', (
        WidgetTester tester,
      ) async {
        final _Harness h = await openTrack(
          tester,
          spies: _TrackSpies(),
          first: () =>
              api.SpotifyImportFailureResult<api.SpotifyTrackLinkOutcome>(
                entry.key,
              ),
          second: open,
        );
        expect(find.text(entry.value), findsOneWidget);
        await _tap(tester, AppStrings.spotifyImportTryAgain);
        expect(h.repository.calls, <String>['linkTrack', 'linkTrack']);
        expect(find.text('Take On Me'), findsOneWidget);
      });
    }

    testWidgets(
      'wrong_kind de una canción en la vista previa: va a linkTrack',
      (WidgetTester tester) async {
        final FakeSpotifyImportsRepository repository =
            FakeSpotifyImportsRepository();
        repository.onPreview = (_) async =>
            const api.SpotifyImportFailureResult(
              api.SpotifyImportErrorCode.wrongKind,
              wrongKind: 'track',
            );
        repository.onLinkTrack = (_) async => open();
        await _open(
          tester,
          repository: repository,
          extraOverrides: _TrackSpies().overrides,
        );
        expect(repository.calls, <String>['preview', 'linkTrack']);
        expect(find.text('Take On Me'), findsOneWidget);
      },
    );

    testWidgets('escritorio: open enseña la fila en la columna central', (
      WidgetTester tester,
    ) async {
      final _TrackSpies spies = _TrackSpies();
      await openTrack(
        tester,
        spies: spies,
        first: open,
        shell: MeloraShell.desktop,
      );
      expect(find.byType(DesktopColumnPage), findsOneWidget);
      expect(find.text('Take On Me'), findsOneWidget);
      expect(spies.downloadCalls, isEmpty);
      expect(spies.matching.requests, 0);
    });
  });
}

TrackListItemResponse _foundRow() => const TrackListItemResponse(
  itemId: 'spotify-link',
  position: 0,
  track: TrackResponse(
    id: 'trk-1',
    title: 'Take On Me',
    artists: <TrackArtistResponse>[
      TrackArtistResponse(
        artistId: 'artist-1',
        name: 'a-ha',
        role: 'primary',
        position: 0,
      ),
    ],
    album: null,
    durationMs: 225000,
    isrc: null,
    variant: TrackVariantResponse(
      versionType: 'original',
      explicitness: 'clean',
      versionLabel: null,
      remasterYear: null,
      isOfficialAudio: true,
    ),
    variantKey: 'vk-trk-1',
    availability: SharedTrackAvailability.metadataOnly,
    artwork: null,
  ),
  userState: UserStateResponse(isLiked: false, inLibrary: false, addedAt: null),
  availability: Availability.notAvailable,
  playbackState: PlaybackState.idle,
  downloadProgress: null,
  pickRef: null,
  failure: null,
  availableActions: <TrackAction>[TrackAction.play, TrackAction.download],
  assetId: null,
  measuredDurationMs: null,
);

/// Cualquier llamada a descargas o a identificar queda anotada: abrir una
/// canción de un enlace no debe pedir ninguna (D-282.2).
class _TrackSpies {
  final _RecordingMatching matching = _RecordingMatching();
  final List<String> downloadCalls = <String>[];

  List<Override> get overrides => <Override>[
    ...quietDownloadRowsReader,
    playbackSchedulerProvider.overrideWithValue((_, _) {}),
    matchingRepositoryProvider.overrideWithValue(matching),
    externalDownloadRepositoryProvider.overrideWithValue(
      _RecordingExternalDownload(downloadCalls),
    ),
    downloadsRepositoryProvider.overrideWithValue(
      _RecordingDownloads(downloadCalls),
    ),
  ];
}

class _RecordingExternalDownload implements ExternalDownloadRepository {
  _RecordingExternalDownload(this.calls);

  final List<String> calls;

  @override
  dynamic noSuchMethod(Invocation invocation) {
    calls.add('external:${invocation.memberName}');
    return Future<void>.value();
  }
}

class _RecordingDownloads implements DownloadsRepository {
  _RecordingDownloads(this.calls);

  final List<String> calls;

  @override
  dynamic noSuchMethod(Invocation invocation) {
    calls.add('downloads:${invocation.memberName}');
    return Future<void>.value();
  }
}

class _RecordingMatching implements MatchingRepository {
  int requests = 0;
  final List<String> readIds = <String>[];
  final List<String?> chosen = <String?>[];

  @override
  Future<ResolutionRequestResult> requestResolution({
    required String baseUrl,
    required String trackId,
  }) async {
    requests++;
    return const ResolutionRequestFailure(MatchingErrorCode.network);
  }

  @override
  Future<ResolutionReadResult> readResolution({
    required String baseUrl,
    required String resolutionId,
  }) async {
    readIds.add(resolutionId);
    return const ResolutionReadSuccess(
      ResolutionResponse(
        id: 'res-9',
        trackId: null,
        state: 'needs_choice',
        targetTitle: 'Take On Me',
        candidates: <MatchCandidateResponse>[
          MatchCandidateResponse(
            videoId: 'vid-live',
            title: 'Take On Me (Live)',
            artists: <String>['a-ha'],
            albumTitle: null,
            durationSeconds: 240,
            isOfficialAudio: false,
            band: MatchBand.medium,
            degradations: <String>[],
            discardReason: null,
          ),
        ],
        discarded: <MatchCandidateResponse>[],
      ),
    );
  }

  @override
  Future<ChoiceResult> choose({
    required String baseUrl,
    required String resolutionId,
    required String? videoId,
  }) async {
    chosen.add(videoId);
    return const ChoiceSuccess(
      ChoiceResponse(state: 'resolved_manual', identityConfirmed: true),
    );
  }
}
