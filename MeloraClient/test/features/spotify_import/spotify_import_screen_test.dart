// W-C2 (M20 §5): pantalla de importación de una playlist, con repositorio
// falso. Cada estado, los errores de §1.4/§1.8, «Continue in background» sin
// cancelar, móvil y escritorio, y movimiento reducido.

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/routing/routes.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/spotify_imports_repository.dart' as api;
import 'package:melora_client/domain/spotify_import.dart';
import 'package:melora_client/features/common/desktop_page.dart';
import 'package:melora_client/features/common/page_header.dart';
import 'package:melora_client/features/spotify_import/spotify_import_screen.dart';
import 'package:melora_client/state/import_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/ui/primary_button.dart';
import 'package:melora_client/ui/progress_strip.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../../support/fake_signed_in_session.dart';
import '../../support/fake_spotify_imports_repository.dart';

const String _link = 'https://open.spotify.com/playlist/37i9dQZF1DX4UtSsGT1Sbe';
const String _albumLink =
    'https://open.spotify.com/album/37i9dQZF1DX4UtSsGT1Sbe';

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
  _Harness(this.container, this.repository, this.timer);

  final ProviderContainer container;
  final FakeSpotifyImportsRepository repository;
  final _Manual timer;
}

Future<_Harness> _open(
  WidgetTester tester, {
  MeloraShell shell = MeloraShell.mobile,
  String? url = _link,
  FakeSpotifyImportsRepository? repository,
  bool disableAnimations = false,
}) async {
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
  return _Harness(container, fake, timer);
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

    testWidgets('enlace de álbum: lo dice y no llama al servidor', (
      WidgetTester tester,
    ) async {
      final _Harness h = await _open(tester, url: _albumLink);
      expect(
        find.text(AppStrings.spotifyImportOtherKindMessage),
        findsOneWidget,
      );
      expect(h.repository.calls, isEmpty);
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
}
