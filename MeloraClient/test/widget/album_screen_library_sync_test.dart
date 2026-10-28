// L-C2 (`single-library-list.md`): guardar o quitar «Saved» desde la página de
// un álbum de YouTube Music se refleja en la lista de la Biblioteca al volver,
// sin esperar a que la lista se relea.

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/features/album/album_screen.dart';
import 'package:melora_client/state/external_library_controller.dart';
import 'package:melora_client/state/saved_albums_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/album_page_json.dart';
import '../support/album_screen_harness.dart';
import '../support/fake_library_saves_repository.dart';
import '../support/ytm_album_fixture.dart';

const String _browseId = 'MPREb_abc';

SavedAlbumEntry _copy() => SavedAlbumEntry(
  savedAt: DateTime.utc(2026, 10, 2),
  album: const SavedAlbum(
    id: 'copy-1',
    title: 'Disco copia',
    releaseDate: null,
    releaseType: 'album',
    totalTracks: null,
    artwork: null,
    primaryArtist: LibraryArtistRef(id: 'a', name: 'A'),
    browseId: _browseId,
  ),
);

Finder _button(MeloraShell shell, String label) =>
    shell == MeloraShell.desktop ? find.text(label) : find.byTooltip(label);

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    group(shell.name, () {
      Future<ProviderContainer> pump(
        WidgetTester tester,
        FakeLibrarySavesRepository saves, {
        required bool isSaved,
      }) async {
        final ProviderContainer container = await pumpAlbumScreen(
          tester,
          shell: shell,
          albums: fakeYtmAlbum(
            browseId: _browseId,
            items: <Map<String, dynamic>>[albumPageCatalogRow()],
            availableActions: const <String>['save_album'],
            isSaved: isSaved,
          ),
          albumRef: ytmAlbumRef(_browseId),
          saves: saves,
        );
        // La Biblioteca ya estaba cargada antes de abrir la página.
        unawaited(
          container.read(savedAlbumsControllerProvider.notifier).reload(),
        );
        await tester.pump();
        await tester.pump();
        return container;
      }

      testWidgets(
        'quitar «Saved» saca la copia de la Biblioteca sin relectura',
        (tester) async {
          final FakeLibrarySavesRepository saves = FakeLibrarySavesRepository(
            albumEntries: <SavedAlbumEntry>[_copy()],
          );
          final ProviderContainer container = await pump(
            tester,
            saves,
            isSaved: true,
          );
          expect(container.read(libraryAlbumsProvider), hasLength(1));
          final int readsBefore = saves.calls
              .where((String c) => c == 'savedAlbums')
              .length;

          await tester.tap(_button(shell, AppStrings.albumSavedState));
          await tester.pump();
          await tester.pump();

          expect(saves.calls, contains('unsaveExternalAlbum:$_browseId'));
          expect(container.read(libraryAlbumsProvider), isEmpty);
          expect(
            saves.calls.where((String c) => c == 'savedAlbums').length,
            readsBefore,
          );
        },
      );

      testWidgets('si quitar falla, la copia vuelve a la Biblioteca y avisa', (
        tester,
      ) async {
        final FakeLibrarySavesRepository saves = FakeLibrarySavesRepository(
          albumEntries: <SavedAlbumEntry>[_copy()],
        );
        final ProviderContainer container = await pump(
          tester,
          saves,
          isSaved: true,
        );
        saves.failWith = LibrarySavesErrorCode.unexpected;

        await tester.tap(_button(shell, AppStrings.albumSavedState));
        await tester.pump();
        await tester.pump();
        await tester.pump();

        expect(container.read(libraryAlbumsProvider), hasLength(1));
        expect(
          container.read(toastControllerProvider).message,
          AppStrings.libraryUpdateFailed,
        );
        expect(_button(shell, AppStrings.albumSavedState), findsOneWidget);
      });

      testWidgets('guardar y salir antes de la respuesta relee la Biblioteca', (
        tester,
      ) async {
        final FakeLibrarySavesRepository saves = FakeLibrarySavesRepository();
        final ProviderContainer container = await pump(
          tester,
          saves,
          isSaved: false,
        );
        final Completer<void> gate = Completer<void>();
        saves.writeGate = gate.future;
        saves.albumEntries = <SavedAlbumEntry>[_copy()];

        await tester.tap(_button(shell, AppStrings.albumSaveShort));
        await tester.pump();
        // Salir de la pantalla con la escritura aún en vuelo.
        unawaited(
          Navigator.of(
            tester.element(find.byType(AlbumScreen)),
          ).pushReplacement(
            MaterialPageRoute<void>(builder: (_) => const SizedBox.shrink()),
          ),
        );
        await tester.pump();
        await tester.pump(const Duration(seconds: 1));
        expect(find.byType(AlbumScreen), findsNothing);
        final int readsBefore = saves.calls
            .where((String c) => c == 'savedAlbums')
            .length;

        gate.complete();
        for (int i = 0; i < 5; i++) {
          await tester.pump();
        }

        expect(
          saves.calls.where((String c) => c == 'savedAlbums').length,
          readsBefore + 1,
        );
        expect(container.read(libraryAlbumsProvider), hasLength(1));
      });

      testWidgets('guardar desde la página añade la copia a la Biblioteca', (
        tester,
      ) async {
        final FakeLibrarySavesRepository saves = FakeLibrarySavesRepository();
        final ProviderContainer container = await pump(
          tester,
          saves,
          isSaved: false,
        );
        expect(container.read(libraryAlbumsProvider), isEmpty);
        // El servidor ya tendrá la copia cuando se relea.
        saves.albumEntries = <SavedAlbumEntry>[_copy()];

        await tester.tap(_button(shell, AppStrings.albumSaveShort));
        for (int i = 0; i < 5; i++) {
          await tester.pump();
        }

        expect(saves.calls, contains('saveExternalAlbum:$_browseId'));
        expect(container.read(libraryAlbumsProvider), hasLength(1));
      });
    });
  }
}
