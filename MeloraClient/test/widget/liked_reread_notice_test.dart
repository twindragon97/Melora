// M22b R104: el aviso de «loved cambió» sólo lo atiende la vista de Liked
// mientras está montada; sin vista, nadie relee Liked.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/features/library/liked_songs_view.dart';
import 'package:melora_client/state/lastfm_sync.dart';
import 'package:melora_client/state/liked_songs_controller.dart';
import 'package:melora_client/state/session_controller.dart';

import '../support/fake_library_saves_repository.dart';
import '../support/fake_liked_view_sort_store.dart';
import '../support/fake_signed_in_session.dart';
import '../support/quiet_downloads_sync.dart';

class _CountingLiked extends LikedSongsController {
  static int reloads = 0;
  static int rereads = 0;

  @override
  LikedSongsState build() => const LikedSongsState(hasLoaded: true);

  @override
  Future<void> reload() async {
    reloads++;
  }

  @override
  Future<void> refreshInPlace() async {
    rereads++;
  }
}

Widget _app(ValueNotifier<bool> showLiked) => MaterialApp(
  theme: MeloraTheme.mobile(),
  home: Scaffold(
    body: ValueListenableBuilder<bool>(
      valueListenable: showLiked,
      builder: (_, bool isLikedShown, _) => isLikedShown
          ? SingleChildScrollView(
              child: LikedSongsView(
                shell: MeloraShell.mobile,
                empty: const Text('empty'),
                rowsBuilder: (items) => const SizedBox(),
              ),
            )
          : const Text('otra pantalla'),
    ),
  ),
);

void main() {
  late ProviderContainer container;

  late ValueNotifier<bool> showLiked;

  Future<void> pumpWith(WidgetTester tester) async {
    showLiked = ValueNotifier<bool>(true);
    _CountingLiked.reloads = 0;
    _CountingLiked.rereads = 0;
    FakeSignedInSession.userId = 'user-a';
    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          sessionControllerProvider.overrideWith(FakeSignedInSession.new),
          likedSongsControllerProvider.overrideWith(_CountingLiked.new),
          librarySavesRepositoryProvider.overrideWithValue(
            FakeLibrarySavesRepository(),
          ),
          likedViewSortStoreProvider.overrideWithValue(
            FakeLikedViewSortStore(),
          ),
          ...quietDownloadsSync,
        ],
        child: _app(showLiked),
      ),
    );
    await tester.pump(const Duration(milliseconds: 100));
    container = ProviderScope.containerOf(
      tester.element(find.byType(Scaffold).first),
    );
  }

  testWidgets('con Liked montada, un aviso relee una vez', (tester) async {
    await pumpWith(tester);
    expect(_CountingLiked.reloads, 1, reason: 'abrir Liked ya lee (D-195)');

    container.read(likedRereadNoticeProvider.notifier).publish();
    await tester.pump();

    expect(_CountingLiked.rereads, 1);
    expect(_CountingLiked.reloads, 1);
  });

  testWidgets('sin Liked montada no relee, aunque se visitara antes', (
    tester,
  ) async {
    await pumpWith(tester);
    showLiked.value = false;
    await tester.pump();
    _CountingLiked.rereads = 0;

    container.read(likedRereadNoticeProvider.notifier).publish();
    await tester.pump();

    expect(_CountingLiked.rereads, 0);
    expect(container.read(likedSongsControllerProvider).hasLoaded, isTrue);
  });
}
