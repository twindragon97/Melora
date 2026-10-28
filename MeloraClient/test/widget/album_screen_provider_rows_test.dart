// Vista única, página `ytm:`: una fila del proveedor (sin `track`) no es
// reproducible ni tiene menú de pista. Se pinta por el flujo externo
// (`inertTrackIds`): su toque ofrece Download del proveedor, no reproduce.

import 'package:flutter/gestures.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/album_page_json.dart';
import '../support/album_screen_harness.dart';
import '../support/fake_album_repository.dart';
import '../support/ytm_album_fixture.dart';

const String _browseId = 'MPREb_provider';

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    group('${shell.name}:', () {
      Future<ProviderContainer> pump(WidgetTester tester) {
        final FakeAlbumRepository albums = fakeYtmAlbum(
          browseId: _browseId,
          items: <Map<String, dynamic>>[albumPageProviderRow()],
        );
        return pumpAlbumScreen(
          tester,
          shell: shell,
          albums: albums,
          albumRef: ytmAlbumRef(_browseId),
        );
      }

      testWidgets('ofrece Download y no tiene menú de pista', (
        WidgetTester tester,
      ) async {
        await pump(tester);

        expect(find.text(AppStrings.actionDownload), findsOneWidget);
        expect(find.byIcon(Icons.more_horiz), findsNothing);

        // Clic secundario sobre la fila: en escritorio abriría el menú.
        final TestGesture gesture = await tester.startGesture(
          tester.getCenter(find.textContaining('Back In Black').first),
          kind: PointerDeviceKind.mouse,
          buttons: kSecondaryMouseButton,
        );
        await gesture.up();
        await tester.pumpAndSettle();
        expect(find.text(AppStrings.actionPlayNext), findsNothing);
        expect(find.text(AppStrings.actionAddToQueue), findsNothing);
      });

      testWidgets('tocar la fila no reproduce: ofrece confirmar la descarga', (
        WidgetTester tester,
      ) async {
        final ProviderContainer container = await pump(tester);

        await tester.tap(find.textContaining('Back In Black').first);
        await tester.pumpAndSettle();

        expect(
          container.read(playbackControllerProvider).currentTrackId,
          isNull,
        );
        expect(find.text(AppStrings.downloadConfirmAction), findsWidgets);
      });
    });
  }
}
