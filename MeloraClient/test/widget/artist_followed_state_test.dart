// M10 C16: el artista simulado (D-100) ya no escribe en el atrezo de seguidos.
// Seguir a un artista real vive en `CatalogArtistScreen`; aquí no se ofrece el
// botón, para que nada parezca funcionar sin hacer nada.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/features/detail/artist_screen.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

const String _artistId = 'artist-acdc';

void main() {
  testWidgets('el artista simulado no ofrece seguir', (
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

    expect(find.byType(ArtistScreen), findsOneWidget);
    expect(find.byTooltip(AppStrings.artistFollow), findsNothing);
    expect(find.byTooltip(AppStrings.artistFollowingState), findsNothing);
  });
}
