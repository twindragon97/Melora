// M10 C19: «Follow» / «Following» en la cabecera de la página externa de
// artista, en las dos shells (`m10-external-library.md` §7.3, §7.5, D-203).
//
// El botón sólo existe si la página trae `follow_artist`; su estado es
// `followedExternalArtistOverrides[browseId] ?? user_state.is_followed`; tocarlo
// escribe por el repositorio con el `browse_id` y, si falla, vuelve atrás.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/external_page_repository.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/data/api/search_responses.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/features/search/external_artist_screen.dart';
import 'package:melora_client/state/external_page_providers.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_external_page_repository.dart';
import '../support/fake_library_saves_repository.dart';

const String _browseId = 'UC_abc';

class _AuthenticatedSession extends SessionController {
  @override
  SessionState build() => const SessionState(
    phase: ConnectionPhase.authenticated,
    server: ServerInfo(
      serverName: 'Melora',
      url: 'http://melora.test',
      productId: 'melora',
      apiVersion: 'v1',
      minimumClientVersion: '1.0.0',
      authenticationRequired: true,
      serverVersion: '1.4.0',
      serverFeatures: <String>[],
    ),
    permissions: <Permission>{},
    rememberDevice: false,
    activeSessions: <Session>[],
  );
}

ExternalPageResult<ExternalArtistPage> _page({
  List<String>? actions,
  bool? isFollowed,
}) {
  return ExternalPageSuccess<ExternalArtistPage>(
    ExternalArtistPage.fromJson(<String, dynamic>{
      'artist': <String, dynamic>{
        'browse_id': _browseId,
        'name': 'Remote Band',
      },
      'top_tracks': <dynamic>[],
      'albums': <dynamic>[],
      'singles': <dynamic>[],
      'related': <dynamic>[],
      'external': <String, dynamic>{'status': 'ok'},
      'available_actions': ?actions,
      if (isFollowed != null)
        'user_state': <String, dynamic>{'is_followed': isFollowed},
    }),
  );
}

Future<ProviderContainer> _pump(
  WidgetTester tester, {
  required MeloraShell shell,
  required FakeLibrarySavesRepository saves,
  required ExternalPageResult<ExternalArtistPage> page,
}) async {
  tester.view.physicalSize = shell == MeloraShell.desktop
      ? const Size(1440, 4000)
      : const Size(412, 4000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final FakeExternalPageRepository repository = FakeExternalPageRepository(
    artistResult: page,
  );
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        platformOverrideProvider.overrideWithValue(shell),
        sessionControllerProvider.overrideWith(_AuthenticatedSession.new),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        librarySavesRepositoryProvider.overrideWithValue(saves),
        toastSchedulerProvider.overrideWithValue((_, _) {}),
        externalArtistPageProvider.overrideWith(
          (ref, String browseId) =>
              repository.artist(baseUrl: 'http://x', browseId: browseId),
        ),
      ],
      child: MaterialApp(
        theme: shell == MeloraShell.desktop
            ? MeloraTheme.desktop()
            : MeloraTheme.mobile(),
        home: const Scaffold(body: ExternalArtistScreen(browseId: _browseId)),
      ),
    ),
  );
  for (int i = 0; i < 10; i++) {
    await tester.pump(const Duration(milliseconds: 100));
  }
  return ProviderScope.containerOf(
    tester.element(find.byType(ExternalArtistScreen)),
  );
}

/// En móvil es el `Tooltip` del botón cuadrado, en escritorio el texto.
Finder _button(MeloraShell shell, String label) =>
    shell == MeloraShell.desktop ? find.text(label) : find.byTooltip(label);

void main() {
  test('el modelo lee la acción y el estado, y tolera su ausencia', () {
    final ExternalArtistPage full =
        (_page(actions: <String>['follow_artist'], isFollowed: true)
                as ExternalPageSuccess<ExternalArtistPage>)
            .page;
    final ExternalArtistPage bare =
        (_page() as ExternalPageSuccess<ExternalArtistPage>).page;

    expect(full.canFollowArtist, isTrue);
    expect(full.isFollowed, isTrue);
    expect(bare.canFollowArtist, isFalse);
    expect(bare.isFollowed, isFalse);
  });

  for (final MeloraShell shell in MeloraShell.values) {
    group(shell.name, () {
      testWidgets('sin `follow_artist` no hay botón', (tester) async {
        await _pump(
          tester,
          shell: shell,
          saves: FakeLibrarySavesRepository(),
          page: _page(isFollowed: true),
        );

        expect(find.text('Remote Band'), findsWidgets);
        expect(_button(shell, AppStrings.artistFollow), findsNothing);
        expect(_button(shell, AppStrings.artistFollowingState), findsNothing);
      });

      testWidgets('«Follow» llama con el browse_id y pasa a «Following»', (
        tester,
      ) async {
        final FakeLibrarySavesRepository saves = FakeLibrarySavesRepository();
        await _pump(
          tester,
          shell: shell,
          saves: saves,
          page: _page(actions: <String>['follow_artist'], isFollowed: false),
        );
        expect(_button(shell, AppStrings.artistFollow), findsOneWidget);

        await tester.tap(_button(shell, AppStrings.artistFollow));
        await tester.pump();
        // Optimista: ya dice «Following» antes de que conteste el servidor.
        expect(_button(shell, AppStrings.artistFollowingState), findsOneWidget);
        await tester.pump();

        expect(saves.calls, contains('followExternalArtist:$_browseId'));
        expect(_button(shell, AppStrings.artistFollowingState), findsOneWidget);
        expect(_button(shell, AppStrings.artistFollow), findsNothing);
      });

      testWidgets('`is_followed: true` pinta «Following» y tocarlo lo quita', (
        tester,
      ) async {
        final FakeLibrarySavesRepository saves = FakeLibrarySavesRepository();
        await _pump(
          tester,
          shell: shell,
          saves: saves,
          page: _page(actions: <String>['follow_artist'], isFollowed: true),
        );
        expect(_button(shell, AppStrings.artistFollowingState), findsOneWidget);

        await tester.tap(_button(shell, AppStrings.artistFollowingState));
        await tester.pump();
        await tester.pump();

        expect(saves.calls, contains('unfollowExternalArtist:$_browseId'));
        expect(_button(shell, AppStrings.artistFollow), findsOneWidget);
      });

      testWidgets('si la escritura falla vuelve a «Follow» y avisa', (
        tester,
      ) async {
        final FakeLibrarySavesRepository saves = FakeLibrarySavesRepository();
        final ProviderContainer container = await _pump(
          tester,
          shell: shell,
          saves: saves,
          page: _page(actions: <String>['follow_artist'], isFollowed: false),
        );
        saves.failWith = LibrarySavesErrorCode.unexpected;

        await tester.tap(_button(shell, AppStrings.artistFollow));
        await tester.pump();
        await tester.pump();
        await tester.pump();

        expect(saves.calls, contains('followExternalArtist:$_browseId'));
        expect(_button(shell, AppStrings.artistFollow), findsOneWidget);
        expect(_button(shell, AppStrings.artistFollowingState), findsNothing);
        expect(
          container.read(toastControllerProvider).message,
          AppStrings.libraryUpdateFailed,
        );
      });
    });
  }
}
