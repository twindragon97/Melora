// M8 C9c: `Artist` ya no lleva `isFollowedByUser`; la pantalla de artista pinta
// «Following» leyendo el estado privado de la biblioteca (`followedArtistIds`).

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/features/detail/artist_screen.dart';
import 'package:melora_client/state/library_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

const String _artistId = 'artist-acdc';

void main() {
  testWidgets('un artista seguido se pinta como Following', (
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
          home: const ArtistScreen(artistId: _artistId),
        ),
      ),
    );
    await tester.pump();
    expect(find.byTooltip(AppStrings.artistFollow), findsOneWidget);

    final ProviderContainer container = ProviderScope.containerOf(
      tester.element(find.byType(ArtistScreen)),
    );
    container
        .read(libraryControllerProvider.notifier)
        .toggleFollowedArtist(_artistId);
    await tester.pump();

    expect(find.byTooltip(AppStrings.artistFollowingState), findsOneWidget);
    expect(find.byTooltip(AppStrings.artistFollow), findsNothing);
  });
}
