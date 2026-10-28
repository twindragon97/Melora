// «Save» / «Saved» en la cabecera de `AlbumScreen` (M10 C8, C20; D-99, D-203),
// en las dos shells y para las dos clases de referencia: un álbum del
// servidor escribe por `/me/library/albums` con su `album_id`, uno de YouTube
// Music por `/me/library/external-albums` con su `browse_id`.
//
// El botón sólo existe si la página trae `save_album`; tocarlo es optimista
// y, si la escritura falla, vuelve atrás y avisa.

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/data/api/album_page.dart';
import 'package:melora_client/data/api/external_page_repository.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/album_page_json.dart';
import '../support/album_screen_harness.dart';
import '../support/fake_album_repository.dart';
import '../support/fake_library_saves_repository.dart';
import '../support/ytm_album_fixture.dart';

const String _albumId = 'al-1';
const String _browseId = 'MPREb_abc';

/// Cómo se monta cada clase de referencia y qué escritura debe provocar.
class _Kind {
  const _Kind({
    required this.name,
    required this.ref,
    required this.saveCall,
    required this.unsaveCall,
    required this.build,
  });

  final String name;
  final String ref;
  final String saveCall;
  final String unsaveCall;
  final FakeAlbumRepository Function(List<String> actions, bool isSaved) build;
}

final List<_Kind> _kinds = <_Kind>[
  _Kind(
    name: 'servidor',
    ref: _albumId,
    saveCall: 'saveAlbum:$_albumId',
    unsaveCall: 'unsaveAlbum:$_albumId',
    build: (List<String> actions, bool isSaved) =>
        FakeAlbumRepository(<String, ExternalPageResult<AlbumPage>>{
          _albumId: ExternalPageSuccess<AlbumPage>(
            AlbumPage.fromJson(
              albumPageJson(availableActions: actions, isSaved: isSaved),
            ),
          ),
        }),
  ),
  _Kind(
    name: 'ytm',
    ref: ytmAlbumRef(_browseId),
    saveCall: 'saveExternalAlbum:$_browseId',
    unsaveCall: 'unsaveExternalAlbum:$_browseId',
    build: (List<String> actions, bool isSaved) => fakeYtmAlbum(
      browseId: _browseId,
      items: <Map<String, dynamic>>[albumPageCatalogRow()],
      availableActions: actions,
      isSaved: isSaved,
    ),
  ),
];

/// En móvil es el `Tooltip` del botón cuadrado, en escritorio el texto.
Finder _button(MeloraShell shell, String label) =>
    shell == MeloraShell.desktop ? find.text(label) : find.byTooltip(label);

void main() {
  test('el modelo lee la acción y el estado, y tolera su ausencia', () {
    final AlbumPage full = AlbumPage.fromJson(albumPageJson(isSaved: true));
    final AlbumPage bare = AlbumPage.fromJson(
      albumPageJson(availableActions: const <String>[]),
    );

    expect(full.canSaveAlbum, isTrue);
    expect(full.isSaved, isTrue);
    expect(bare.canSaveAlbum, isFalse);
    expect(bare.isSaved, isFalse);
  });

  for (final _Kind kind in _kinds) {
    for (final MeloraShell shell in MeloraShell.values) {
      group('${kind.name} / ${shell.name}', () {
        Future<ProviderContainer> pump(
          WidgetTester tester, {
          required FakeLibrarySavesRepository saves,
          List<String> actions = const <String>['save_album'],
          bool isSaved = false,
        }) => pumpAlbumScreen(
          tester,
          shell: shell,
          albums: kind.build(actions, isSaved),
          albumRef: kind.ref,
          saves: saves,
        );

        testWidgets('sin `save_album` el botón no aparece', (tester) async {
          await pump(
            tester,
            saves: FakeLibrarySavesRepository(),
            actions: const <String>[],
            isSaved: true,
          );

          expect(find.text('Thunderstruck'), findsOneWidget);
          expect(_button(shell, AppStrings.albumSaveShort), findsNothing);
          expect(_button(shell, AppStrings.albumSavedState), findsNothing);
        });

        testWidgets('«Save» escribe y pasa a «Saved» al instante', (
          tester,
        ) async {
          final FakeLibrarySavesRepository saves = FakeLibrarySavesRepository();
          await pump(tester, saves: saves);
          expect(_button(shell, AppStrings.albumSaveShort), findsOneWidget);
          expect(_button(shell, AppStrings.albumSavedState), findsNothing);

          await tester.tap(_button(shell, AppStrings.albumSaveShort));
          await tester.pump();
          // Optimista: ya dice «Saved» antes de que conteste el servidor.
          expect(_button(shell, AppStrings.albumSavedState), findsOneWidget);
          await tester.pump();

          expect(saves.calls, contains(kind.saveCall));
          expect(_button(shell, AppStrings.albumSavedState), findsOneWidget);
          expect(_button(shell, AppStrings.albumSaveShort), findsNothing);
        });

        testWidgets('`is_saved: true` pinta «Saved» y tocarlo lo quita', (
          tester,
        ) async {
          final FakeLibrarySavesRepository saves = FakeLibrarySavesRepository(
            savedAlbumIds: <String>{_albumId},
          );
          await pump(tester, saves: saves, isSaved: true);
          expect(_button(shell, AppStrings.albumSavedState), findsOneWidget);

          await tester.tap(_button(shell, AppStrings.albumSavedState));
          await tester.pump();
          await tester.pump();

          expect(saves.calls, contains(kind.unsaveCall));
          expect(_button(shell, AppStrings.albumSaveShort), findsOneWidget);
        });

        testWidgets('si la escritura falla vuelve a «Save» y avisa', (
          tester,
        ) async {
          final FakeLibrarySavesRepository saves = FakeLibrarySavesRepository();
          final ProviderContainer container = await pump(tester, saves: saves);
          saves.failWith = LibrarySavesErrorCode.unexpected;

          await tester.tap(_button(shell, AppStrings.albumSaveShort));
          await tester.pump();
          await tester.pump();
          await tester.pump();

          expect(saves.calls, contains(kind.saveCall));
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
}
