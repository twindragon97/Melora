// M10 C20: «Save» / «Saved» en la cabecera de la página externa de álbum,
// (`m10-external-library.md` §7.13, D-203).
//
// El botón sólo existe si la página trae `save_album`; su estado es
// `savedExternalAlbumOverrides[browseId] ?? user_state.is_saved`; tocarlo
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
import 'package:melora_client/features/search/external_album_screen.dart';
import 'package:melora_client/state/external_page_providers.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_external_page_repository.dart';
import '../support/fake_library_saves_repository.dart';

const String _browseId = 'MPREb_abc';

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

ExternalPageResult<ExternalAlbumPage> _page({
  List<String>? actions,
  bool? isSaved,
}) {
  return ExternalPageSuccess<ExternalAlbumPage>(
    ExternalAlbumPage.fromJson(<String, dynamic>{
      'album': <String, dynamic>{
        'browse_id': _browseId,
        'title': 'Remote Album',
      },
      'tracks': <dynamic>[],
      'external': <String, dynamic>{'status': 'ok'},
      'available_actions': ?actions,
      if (isSaved != null) 'user_state': <String, dynamic>{'is_saved': isSaved},
    }),
  );
}

Future<ProviderContainer> _pump(
  WidgetTester tester, {
  required MeloraShell shell,
  required FakeLibrarySavesRepository saves,
  required ExternalPageResult<ExternalAlbumPage> page,
}) async {
  tester.view.physicalSize = shell == MeloraShell.desktop
      ? const Size(1440, 4000)
      : const Size(412, 4000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final FakeExternalPageRepository repository = FakeExternalPageRepository(
    albumResult: page,
  );
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        platformOverrideProvider.overrideWithValue(shell),
        sessionControllerProvider.overrideWith(_AuthenticatedSession.new),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        librarySavesRepositoryProvider.overrideWithValue(saves),
        toastSchedulerProvider.overrideWithValue((_, _) {}),
        externalAlbumPageProvider.overrideWith(
          (ref, String browseId) =>
              repository.album(baseUrl: 'http://x', browseId: browseId),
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
  for (int i = 0; i < 10; i++) {
    await tester.pump(const Duration(milliseconds: 100));
  }
  return ProviderScope.containerOf(
    tester.element(find.byType(ExternalAlbumScreen)),
  );
}

/// En móvil es el `Tooltip` del botón cuadrado, en escritorio el texto.
Finder _button(MeloraShell shell, String label) =>
    shell == MeloraShell.desktop ? find.text(label) : find.byTooltip(label);

void main() {
  test('el modelo lee la acción y el estado, y tolera su ausencia', () {
    final ExternalAlbumPage full =
        (_page(actions: <String>['save_album'], isSaved: true)
                as ExternalPageSuccess<ExternalAlbumPage>)
            .page;
    final ExternalAlbumPage bare =
        (_page() as ExternalPageSuccess<ExternalAlbumPage>).page;

    expect(full.canSaveAlbum, isTrue);
    expect(full.isSaved, isTrue);
    expect(bare.canSaveAlbum, isFalse);
    expect(bare.isSaved, isFalse);
  });

  for (final MeloraShell shell in MeloraShell.values) {
    group(shell.name, () {
      testWidgets('sin `save_album` no hay botón', (tester) async {
        await _pump(
          tester,
          shell: shell,
          saves: FakeLibrarySavesRepository(),
          page: _page(isSaved: true),
        );

        expect(find.text('Remote Album'), findsWidgets);
        expect(_button(shell, AppStrings.albumSaveShort), findsNothing);
        expect(_button(shell, AppStrings.albumSavedState), findsNothing);
      });

      testWidgets('«Save» llama con el browse_id y pasa a «Saved»', (
        tester,
      ) async {
        final FakeLibrarySavesRepository saves = FakeLibrarySavesRepository();
        await _pump(
          tester,
          shell: shell,
          saves: saves,
          page: _page(actions: <String>['save_album'], isSaved: false),
        );
        expect(_button(shell, AppStrings.albumSaveShort), findsOneWidget);

        await tester.tap(_button(shell, AppStrings.albumSaveShort));
        await tester.pump();
        // Optimista: ya dice «Saved» antes de que conteste el servidor.
        expect(_button(shell, AppStrings.albumSavedState), findsOneWidget);
        await tester.pump();

        expect(saves.calls, contains('saveExternalAlbum:$_browseId'));
        expect(_button(shell, AppStrings.albumSavedState), findsOneWidget);
        expect(_button(shell, AppStrings.albumSaveShort), findsNothing);
      });

      testWidgets('`is_saved: true` pinta «Saved» y tocarlo lo quita', (
        tester,
      ) async {
        final FakeLibrarySavesRepository saves = FakeLibrarySavesRepository();
        await _pump(
          tester,
          shell: shell,
          saves: saves,
          page: _page(actions: <String>['save_album'], isSaved: true),
        );
        expect(_button(shell, AppStrings.albumSavedState), findsOneWidget);

        await tester.tap(_button(shell, AppStrings.albumSavedState));
        await tester.pump();
        await tester.pump();

        expect(saves.calls, contains('unsaveExternalAlbum:$_browseId'));
        expect(_button(shell, AppStrings.albumSaveShort), findsOneWidget);
      });

      testWidgets('si la escritura falla vuelve a «Save» y avisa', (
        tester,
      ) async {
        final FakeLibrarySavesRepository saves = FakeLibrarySavesRepository();
        final ProviderContainer container = await _pump(
          tester,
          shell: shell,
          saves: saves,
          page: _page(actions: <String>['save_album'], isSaved: false),
        );
        saves.failWith = LibrarySavesErrorCode.unexpected;

        await tester.tap(_button(shell, AppStrings.albumSaveShort));
        await tester.pump();
        await tester.pump();
        await tester.pump();

        expect(saves.calls, contains('saveExternalAlbum:$_browseId'));
        expect(_button(shell, AppStrings.albumSaveShort), findsOneWidget);
        expect(_button(shell, AppStrings.albumSavedState), findsNothing);
        expect(
          container.read(toastControllerProvider).message,
          AppStrings.libraryUpdateFailed,
        );
      });
    });
  }
}
