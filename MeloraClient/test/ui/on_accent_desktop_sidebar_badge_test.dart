// M30 B10: la insignia de la barra lateral de escritorio se pinta sobre el
// degradado `navCount`. Su estilo `AppTypography.badge` lleva `textPrimary`
// dentro (casi negro en claro), así que el color se fija a `onAccent`.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/app_colors.dart';
import 'package:melora_client/app/theme/app_palette.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/features/shell/desktop_sidebar.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/server_downloads_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/data/api/playlists_repository.dart';

import '../support/fake_playlists_repository.dart';
import '../support/fake_signed_in_session.dart';
import '../support/quiet_downloads_sync.dart';

Future<Color> _badgeColor(WidgetTester tester) async {
  FakeSignedInSession.userId = 'user-a';
  tester.view.physicalSize = const Size(1440, 1000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        ...quietDownloadsSync,
        platformOverrideProvider.overrideWithValue(MeloraShell.desktop),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        toastSchedulerProvider.overrideWithValue((_, _) {}),
        playlistsRepositoryProvider.overrideWithValue(
          FakePlaylistsRepository(),
        ),
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        serverDownloadsBadgeProvider.overrideWithValue(7),
      ],
      child: MaterialApp(
        theme: MeloraTheme.desktop(),
        home: const Scaffold(
          body: Row(
            children: <Widget>[
              DesktopSidebar(location: '/', compact: false),
              Expanded(child: SizedBox()),
            ],
          ),
        ),
      ),
    ),
  );
  await tester.pump(const Duration(milliseconds: 100));
  return tester.widget<Text>(find.text('7')).style!.color!;
}

void main() {
  tearDown(() => AppColors.activate(AppPalette.dark));

  testWidgets('la insignia de Downloads escribe con onAccent en claro', (
    tester,
  ) async {
    AppColors.activate(AppPalette.light);
    final Color color = await _badgeColor(tester);

    expect(color, AppPalette.light.onAccent);
    expect(color, isNot(AppPalette.light.textPrimary));
  });

  testWidgets('en oscuro la insignia vale lo de siempre', (tester) async {
    expect(await _badgeColor(tester), AppPalette.dark.textPrimary);
  });
}
