// M23c C6: «Go to radio» en el menú de pista. Sólo pistas de catálogo; el 409
// no navega y explica el motivo. El servidor (S10) aún no existe: el
// repositorio es falso y devuelve lo que dice el contrato de m23c §4.5.

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/data/api/mixes_repository.dart';
import 'package:melora_client/data/api/playlists_repository.dart'
    show playlistsRepositoryProvider;
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/features/detail/detail_scaffold.dart';
import 'package:melora_client/features/detail/go_to_radio.dart'
    show startRadioFrom;
import 'package:melora_client/state/mixes_providers.dart';
import 'package:melora_client/state/server_catalog_controller.dart'
    show trackListItemFromResponse;
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../../support/album_detail_fixture.dart';
import '../../support/fake_library_saves_repository.dart';
import '../../support/fake_playlists_repository.dart';

const String _mixSentinel = 'PANTALLA DE MIX';

class _Session extends SessionController {
  @override
  SessionState build() => const SessionState.initial().copyWith(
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

/// Sesión iniciada que puede cerrarse y reabrirse. Al cerrar descarta el aviso
/// visible, como hace `SessionController` de verdad.
class _AuthSession extends _Session {
  @override
  SessionState build() =>
      super.build().copyWith(phase: ConnectionPhase.authenticated);

  void signOutLocally() {
    ref.read(toastControllerProvider.notifier).dismiss();
    state = state.copyWith(phase: ConnectionPhase.authRequired);
  }

  void signInLocally() =>
      state = state.copyWith(phase: ConnectionPhase.authenticated);
}

class _RadioRepository implements MixesRepository {
  _RadioRepository(this.result, {this.gate});

  final MixesResult<MixSummary> result;

  /// Si está, la respuesta espera a que se complete: deja la petición en vuelo.
  final Completer<void>? gate;
  final List<(RadioEntryKind, String)> requests = <(RadioEntryKind, String)>[];

  @override
  Future<MixesResult<MixSummary>> startRadio({
    required String baseUrl,
    required RadioEntryKind entryKind,
    required String entryId,
  }) async {
    requests.add((entryKind, entryId));
    await gate?.future;
    return result;
  }

  @override
  dynamic noSuchMethod(Invocation invocation) =>
      throw UnimplementedError('${invocation.memberName}');
}

MixSummary _radio() => MixSummary(
  id: 'radio-1',
  kind: MixKind.radio,
  slot: 1,
  generatedAt: DateTime.utc(2026, 11, 5),
  itemCount: 0,
  artistNames: const <String>[],
  origin: MixOrigin.onDemand,
  isFilling: true,
);

TrackListItem _catalogItem() => trackListItemFromResponse(
  albumDetailFirstRow(albumId: 'al-1', albumTitle: 'Atlas', artistId: 'ar-1'),
).copyWith(availableActions: const <TrackAction>[TrackAction.addToPlaylist]);

TrackListItem _externalItem() {
  final TrackListItem catalog = _catalogItem();
  return catalog.copyWith(track: catalog.track.copyWith(variantKey: ''));
}

Future<ProviderContainer> _pump(
  WidgetTester tester,
  MeloraShell shell,
  _RadioRepository repository,
  Widget Function(BuildContext, WidgetRef) button, {
  bool authenticated = false,
}) async {
  tester.view.physicalSize = const Size(1000, 2000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final GoRouter router = GoRouter(
    routes: <RouteBase>[
      GoRoute(
        path: '/',
        builder: (_, _) => Scaffold(
          body: Consumer(
            builder: (BuildContext context, WidgetRef ref, _) =>
                button(context, ref),
          ),
        ),
      ),
      GoRoute(
        path: '/mix/:id',
        builder: (_, GoRouterState state) =>
            Text('$_mixSentinel ${state.pathParameters['id']}'),
      ),
    ],
  );
  addTearDown(router.dispose);
  final ProviderContainer container = ProviderContainer(
    overrides: [
      platformOverrideProvider.overrideWithValue(shell),
      sessionControllerProvider.overrideWith(
        authenticated ? _AuthSession.new : _Session.new,
      ),
      playlistsRepositoryProvider.overrideWithValue(FakePlaylistsRepository()),
      mixesRepositoryProvider.overrideWithValue(repository),
      toastSchedulerProvider.overrideWithValue((_, _) {}),
      librarySavesRepositoryProvider.overrideWithValue(
        FakeLibrarySavesRepository(),
      ),
    ],
  );
  addTearDown(container.dispose);
  await tester.pumpWidget(
    UncontrolledProviderScope(
      container: container,
      child: MaterialApp.router(
        theme: shell == MeloraShell.mobile
            ? MeloraTheme.mobile()
            : MeloraTheme.desktop(),
        routerConfig: router,
      ),
    ),
  );
  await tester.pump();
  return container;
}

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    group('${shell.name}:', () {
      testWidgets('el menú de una pista de catálogo ofrece «Go to radio»', (
        WidgetTester tester,
      ) async {
        late List<TrackAction> actions;
        await _pump(
          tester,
          shell,
          _RadioRepository(MixesSuccess<MixSummary>(_radio())),
          (BuildContext context, WidgetRef ref) {
            actions = menuActionsFor(ref, _catalogItem(), null);
            return const SizedBox();
          },
        );

        expect(actions, contains(TrackAction.goToRadio));
        expect(trackActionLabel(TrackAction.goToRadio), 'Go to radio');
      });

      testWidgets('una fila externa no lo ofrece', (WidgetTester tester) async {
        late List<TrackAction> actions;
        await _pump(
          tester,
          shell,
          _RadioRepository(MixesSuccess<MixSummary>(_radio())),
          (BuildContext context, WidgetRef ref) {
            actions = menuActionsFor(ref, _externalItem(), null);
            return const SizedBox();
          },
        );

        expect(actions, isNotEmpty);
        expect(actions, isNot(contains(TrackAction.goToRadio)));
      });

      testWidgets('pedirla manda la pista y abre la pantalla del mix', (
        WidgetTester tester,
      ) async {
        final _RadioRepository repository = _RadioRepository(
          MixesSuccess<MixSummary>(_radio()),
        );
        final TrackListItem item = _catalogItem();
        await _pump(
          tester,
          shell,
          repository,
          (BuildContext context, WidgetRef ref) => TextButton(
            onPressed: () =>
                handleTrackAction(context, ref, item, TrackAction.goToRadio),
            child: const Text('GO'),
          ),
        );

        await tester.tap(find.text('GO'));
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 500));
        await tester.pump(const Duration(milliseconds: 500));

        expect(repository.requests, <(RadioEntryKind, String)>[
          (RadioEntryKind.track, item.track.id),
        ]);
        expect(find.text('$_mixSentinel radio-1'), findsOneWidget);
      });

      testWidgets('un segundo toque en vuelo no repite el POST ni la pantalla', (
        WidgetTester tester,
      ) async {
        final Completer<void> gate = Completer<void>();
        final _RadioRepository repository = _RadioRepository(
          MixesSuccess<MixSummary>(_radio()),
          gate: gate,
        );
        await _pump(
          tester,
          shell,
          repository,
          (BuildContext context, WidgetRef ref) => TextButton(
            onPressed: () => startRadioFrom(
              context,
              ref,
              entryKind: RadioEntryKind.album,
              entryId: 'al-1',
            ),
            child: const Text('GO'),
          ),
        );

        await tester.tap(find.text('GO'));
        await tester.pump();
        await tester.tap(find.text('GO'));
        await tester.pump();
        gate.complete();
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 500));
        await tester.pump(const Duration(milliseconds: 500));

        expect(repository.requests, hasLength(1));
        expect(find.text('$_mixSentinel radio-1'), findsOneWidget);
      });

      testWidgets('tras un error la guarda se libera y se puede reintentar', (
        WidgetTester tester,
      ) async {
        final _RadioRepository repository = _RadioRepository(
          const MixesFailure<MixSummary>(MixesErrorCode.network),
        );
        await _pump(
          tester,
          shell,
          repository,
          (BuildContext context, WidgetRef ref) => TextButton(
            onPressed: () => startRadioFrom(
              context,
              ref,
              entryKind: RadioEntryKind.album,
              entryId: 'al-err',
            ),
            child: const Text('GO'),
          ),
        );

        for (int i = 0; i < 2; i++) {
          await tester.tap(find.text('GO'));
          await tester.pump();
          await tester.pump(const Duration(milliseconds: 500));
        }

        expect(repository.requests, hasLength(2));
      });

      testWidgets('con el origen desmontado avisa de que la radio está lista', (
        WidgetTester tester,
      ) async {
        final Completer<void> gate = Completer<void>();
        final ValueNotifier<bool> visible = ValueNotifier<bool>(true);
        addTearDown(visible.dispose);
        final _RadioRepository repository = _RadioRepository(
          MixesSuccess<MixSummary>(_radio()),
          gate: gate,
        );
        final ProviderContainer container = await _pump(
          tester,
          shell,
          repository,
          (BuildContext context, WidgetRef ref) =>
              ValueListenableBuilder<bool>(
                valueListenable: visible,
                // El `Builder` da al botón su propio contexto, que se desmonta
                // al ocultarlo (el del `ValueListenableBuilder` sigue vivo).
                builder: (BuildContext _, bool isVisible, _) => isVisible
                    ? Builder(
                        builder: (BuildContext buttonContext) => TextButton(
                          onPressed: () => startRadioFrom(
                            buttonContext,
                            ref,
                            entryKind: RadioEntryKind.album,
                            entryId: 'al-gone',
                          ),
                          child: const Text('GO'),
                        ),
                      )
                    : const SizedBox(),
              ),
        );

        await tester.tap(find.text('GO'));
        await tester.pump();
        visible.value = false;
        await tester.pump();
        gate.complete();
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 500));

        expect(find.textContaining(_mixSentinel), findsNothing);
        expect(
          container.read(toastControllerProvider).message,
          AppStrings.radioReady,
        );
      });

      for (final MixesResult<MixSummary> outcome in <MixesResult<MixSummary>>[
        MixesSuccess<MixSummary>(_radio()),
        const MixesFailure<MixSummary>(MixesErrorCode.radioUnavailable),
      ]) {
        testWidgets(
          'R-c12: la respuesta (${outcome.runtimeType}) tras cerrar sesión no '
          'avisa ni navega',
          (WidgetTester tester) async {
            final Completer<void> gate = Completer<void>();
            final ProviderContainer container = await _pump(
              tester,
              shell,
              _RadioRepository(outcome, gate: gate),
              (BuildContext context, WidgetRef ref) => TextButton(
                onPressed: () => startRadioFrom(
                  context,
                  ref,
                  entryKind: RadioEntryKind.album,
                  entryId: 'al-1',
                ),
                child: const Text('GO'),
              ),
              authenticated: true,
            );

            await tester.tap(find.text('GO'));
            await tester.pump();
            (container.read(sessionControllerProvider.notifier) as _AuthSession)
                .signOutLocally();
            await tester.pump();
            gate.complete();
            await tester.pump();
            await tester.pump(const Duration(milliseconds: 500));
            await tester.pump(const Duration(milliseconds: 500));

            expect(container.read(toastControllerProvider).message, isNull);
            expect(find.textContaining(_mixSentinel), findsNothing);
          },
        );
      }

      testWidgets('R-c12: tras cerrar sesión el toque de B sí lanza su radio', (
        WidgetTester tester,
      ) async {
        final Completer<void> gate = Completer<void>();
        final _RadioRepository repository = _RadioRepository(
          MixesSuccess<MixSummary>(_radio()),
          gate: gate,
        );
        final ProviderContainer container = await _pump(
          tester,
          shell,
          repository,
          (BuildContext context, WidgetRef ref) => TextButton(
            onPressed: () => startRadioFrom(
              context,
              ref,
              entryKind: RadioEntryKind.album,
              entryId: 'al-1',
            ),
            child: const Text('GO'),
          ),
          authenticated: true,
        );
        final _AuthSession session =
            container.read(sessionControllerProvider.notifier) as _AuthSession;

        await tester.tap(find.text('GO'));
        await tester.pump();
        session.signOutLocally();
        await tester.pump();
        session.signInLocally();
        await tester.pump();
        await tester.tap(find.text('GO'));
        await tester.pump();

        expect(repository.requests, hasLength(2));
        gate.complete();
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 500));
        await tester.pump(const Duration(milliseconds: 500));
      });

      testWidgets('409 no navega y explica que falta Last.fm', (
        WidgetTester tester,
      ) async {
        final _RadioRepository repository = _RadioRepository(
          const MixesFailure<MixSummary>(MixesErrorCode.radioUnavailable),
        );
        final TrackListItem item = _catalogItem();
        final ProviderContainer container = await _pump(
          tester,
          shell,
          repository,
          (BuildContext context, WidgetRef ref) => TextButton(
            onPressed: () =>
                handleTrackAction(context, ref, item, TrackAction.goToRadio),
            child: const Text('GO'),
          ),
        );

        await tester.tap(find.text('GO'));
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 500));

        expect(find.textContaining(_mixSentinel), findsNothing);
        expect(find.text('GO'), findsOneWidget);
        expect(
          container.read(toastControllerProvider).message,
          AppStrings.radioNeedsLastFm,
        );
      });

      testWidgets('tope diario no navega y avisa con su propio texto', (
        WidgetTester tester,
      ) async {
        final _RadioRepository repository = _RadioRepository(
          const MixesFailure<MixSummary>(MixesErrorCode.radioDailyLimit),
        );
        final TrackListItem item = _catalogItem();
        final ProviderContainer container = await _pump(
          tester,
          shell,
          repository,
          (BuildContext context, WidgetRef ref) => TextButton(
            onPressed: () =>
                handleTrackAction(context, ref, item, TrackAction.goToRadio),
            child: const Text('GO'),
          ),
        );

        await tester.tap(find.text('GO'));
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 500));

        expect(find.textContaining(_mixSentinel), findsNothing);
        expect(find.text('GO'), findsOneWidget);
        final String? message = container.read(toastControllerProvider).message;
        expect(message, AppStrings.radioDailyLimit);
        expect(message, isNot(AppStrings.radioRateLimited));
      });
    });
  }
}
