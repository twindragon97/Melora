// M8 C9b: `Album` ya no lleva `isSavedByUser`; la pantalla de álbum pinta
// «guardado» leyendo el estado privado de la biblioteca (`savedAlbumIds`).

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/features/detail/album_screen.dart';
import 'package:melora_client/state/library_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

const String _albumId = 'album-acdc-back-in-black';

void main() {
  testWidgets('un álbum guardado se pinta como guardado', (
    WidgetTester tester,
  ) async {
    tester.view.physicalSize = const Size(412, 4000);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
        ],
        child: MaterialApp(
          theme: MeloraTheme.mobile(),
          home: const AlbumScreen(albumId: _albumId),
        ),
      ),
    );
    await tester.pump();
    expect(find.byTooltip(AppStrings.albumSave), findsOneWidget);

    final ProviderContainer container = ProviderScope.containerOf(
      tester.element(find.byType(AlbumScreen)),
    );
    container
        .read(libraryControllerProvider.notifier)
        .toggleSavedAlbum(_albumId);
    await tester.pump();

    expect(find.byTooltip(AppStrings.albumSavedState), findsOneWidget);
    expect(find.byTooltip(AppStrings.albumSave), findsNothing);
  });
}
