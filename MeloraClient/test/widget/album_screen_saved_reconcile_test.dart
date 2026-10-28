// D-195 entre dispositivos, ahora por la lectura de la página del álbum: un
// álbum guardado aquí y quitado desde otro dispositivo se ve quitado al releer
// la página (UUID y `ytm:`), pero la relectura no retira el override de un
// guardado todavía en vuelo.

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/data/api/album_page.dart';
import 'package:melora_client/data/api/external_page_repository.dart';
import 'package:melora_client/state/external_page_providers.dart';
import 'package:melora_client/state/library_saves_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/album_page_json.dart';
import '../support/album_screen_harness.dart';
import '../support/fake_album_repository.dart';
import '../support/fake_library_saves_repository.dart';
import '../support/ytm_album_fixture.dart';

const String _albumId = 'al-1';
const String _browseId = 'MPREb_abc';

class _Kind {
  const _Kind(this.name, this.ref, this.build, this.override, this.save);

  final String name;
  final String ref;

  /// El servidor dice «no guardado» al leer la página.
  final FakeAlbumRepository Function() build;
  final bool? Function(LibrarySavesState) override;
  final Future<void> Function(LibrarySavesController) save;
}

final List<_Kind> _kinds = <_Kind>[
  _Kind(
    'servidor',
    _albumId,
    () => FakeAlbumRepository(<String, ExternalPageResult<AlbumPage>>{
      _albumId: ExternalPageSuccess<AlbumPage>(
        AlbumPage.fromJson(albumPageJson()),
      ),
    }),
    (LibrarySavesState s) => s.savedAlbumOverrides[_albumId],
    (LibrarySavesController c) => c.saveAlbum(_albumId),
  ),
  _Kind(
    'ytm',
    ytmAlbumRef(_browseId),
    () => fakeYtmAlbum(
      browseId: _browseId,
      items: <Map<String, dynamic>>[albumPageCatalogRow()],
    ),
    (LibrarySavesState s) => s.savedExternalAlbumOverrides[_browseId],
    (LibrarySavesController c) => c.saveExternalAlbum(_browseId),
  ),
];

Future<void> _settle(WidgetTester tester) async {
  for (int i = 0; i < 6; i++) {
    await tester.pump(const Duration(milliseconds: 100));
  }
}

void main() {
  for (final _Kind kind in _kinds) {
    for (final MeloraShell shell in MeloraShell.values) {
      group('${kind.name} / ${shell.name}', () {
        testWidgets('la página releída dice no guardado: manda el servidor', (
          WidgetTester tester,
        ) async {
          final ProviderContainer container = await pumpAlbumScreen(
            tester,
            shell: shell,
            albums: kind.build(),
            albumRef: kind.ref,
          );
          await kind.save(
            container.read(librarySavesControllerProvider.notifier),
          );
          await _settle(tester);
          expect(
            kind.override(container.read(librarySavesControllerProvider)),
            isTrue,
          );
          expect(
            shell == MeloraShell.desktop
                ? find.text(AppStrings.albumSavedState)
                : find.byTooltip(AppStrings.albumSavedState),
            findsOneWidget,
          );

          container.invalidate(albumPageProvider(kind.ref));
          await _settle(tester);

          expect(
            kind.override(container.read(librarySavesControllerProvider)),
            isFalse,
          );
          expect(
            shell == MeloraShell.desktop
                ? find.text(AppStrings.albumSaveShort)
                : find.byTooltip(AppStrings.albumSaveShort),
            findsOneWidget,
          );
        });

        testWidgets('con el guardado en vuelo, la página releída no retira '
            'el override', (WidgetTester tester) async {
          final FakeLibrarySavesRepository saves = FakeLibrarySavesRepository();
          final ProviderContainer container = await pumpAlbumScreen(
            tester,
            shell: shell,
            albums: kind.build(),
            albumRef: kind.ref,
            saves: saves,
          );
          final Completer<void> gate = Completer<void>();
          saves.writeGate = gate.future;

          final Future<void> write = kind.save(
            container.read(librarySavesControllerProvider.notifier),
          );
          await tester.pump();
          container.invalidate(albumPageProvider(kind.ref));
          await _settle(tester);

          expect(
            kind.override(container.read(librarySavesControllerProvider)),
            isTrue,
          );
          gate.complete();
          await write;
          await _settle(tester);
        });
      });
    }
  }
}
