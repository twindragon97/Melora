// Pulsar la caja de búsqueda de la barra de título tiene que dejar el cursor
// dentro a la primera. Entrar en Búsqueda monta una página nueva que se lleva
// el foco, así que pedirlo antes de navegar no servía y había que pulsar dos
// veces.

import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/routing/desktop_router.dart';
import 'package:melora_client/app/routing/routes.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/state/server_downloads_controller.dart';
import 'package:melora_client/state/external_download_controller.dart';
import 'package:melora_client/state/import_controller.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/data/api/handshake_repository.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/quiet_downloads_sync.dart';
import '../support/fake_auth_repository.dart';
import '../support/fake_handshake_repository.dart';
import '../support/fake_token_store.dart';
import '../support/fake_record_store.dart';

Future<void> _loadFonts() async {
  final FontLoader jakarta = FontLoader('PlusJakartaSans');
  for (final FileSystemEntity file in Directory('assets/fonts').listSync()) {
    if (!file.path.endsWith('.ttf')) {
      continue;
    }
    final Uint8List bytes = File(file.path).readAsBytesSync();
    jakarta.addFont(Future<ByteData>.value(ByteData.view(bytes.buffer)));
  }
  await jakarta.load();
}

void main() {
  setUpAll(_loadFonts);

  Future<GoRouter> pumpDesktopApp(WidgetTester tester) async {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(1440, 900);
    addTearDown(tester.view.reset);

    final ProviderContainer container = ProviderContainer(
      overrides: [
        ...quietDownloadsSync,
        platformOverrideProvider.overrideWithValue(MeloraShell.desktop),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        toastSchedulerProvider.overrideWithValue((_, _) {}),
        downloadTickSchedulerProvider.overrideWithValue((_, _) => () {}),
        serverDownloadsPollSchedulerProvider.overrideWithValue((_, _) {}),
        importSchedulerProvider.overrideWithValue((_, _) {}),
        handshakeRepositoryProvider.overrideWithValue(
          FakeHandshakeRepository(alwaysSucceedingHandshakeHandler),
        ),
        authRepositoryProvider.overrideWithValue(
          alwaysSucceedingAuthRepository(),
        ),
        // M4 paso 8: ver la misma nota en `routes_test.dart`.
        tokenStoreProvider.overrideWithValue(FakeTokenStore()),
        listenOutboxStoreProvider.overrideWithValue(FakeRecordStore()),
      ],
    );
    addTearDown(container.dispose);
    // `signIn` ya no acepta sesión sin `server` conectado (B1, revisión M3).
    await container
        .read(sessionControllerProvider.notifier)
        .connect('https://melora.test');
    await container
        .read(sessionControllerProvider.notifier)
        .signIn(
          username: 'joel',
          password: 'irrelevant-password',
          rememberDevice: true,
        );

    final GoRouter router = buildDesktopRouter();
    addTearDown(router.dispose);
    await tester.pumpWidget(
      UncontrolledProviderScope(
        container: container,
        child: MaterialApp.router(
          theme: MeloraTheme.desktop(),
          routerConfig: router,
        ),
      ),
    );
    await tester.pump(const Duration(seconds: 3));
    return router;
  }

  /// El campo de la barra de título: el que lleva el texto de ayuda del
  /// buscador global.
  Finder titleBarSearchField() => find.byWidgetPredicate(
    (Widget widget) =>
        widget is TextField &&
        widget.decoration?.hintText == AppStrings.desktopSearchHint,
  );

  bool titleBarSearchHasFocus(WidgetTester tester) =>
      tester.widget<TextField>(titleBarSearchField()).focusNode?.hasFocus ??
      false;

  testWidgets('pulsar la caja de búsqueda desde Inicio deja el foco dentro', (
    WidgetTester tester,
  ) async {
    final GoRouter router = await pumpDesktopApp(tester);
    router.go(Routes.home);
    await tester.pumpAndSettle();
    expect(titleBarSearchHasFocus(tester), isFalse);

    await tester.tap(find.text(AppStrings.desktopSearchHint));
    await tester.pumpAndSettle();

    expect(
      router.routerDelegate.currentConfiguration.uri.toString(),
      Routes.search,
    );
    expect(
      titleBarSearchHasFocus(tester),
      isTrue,
      reason: 'una sola pulsación tiene que bastar',
    );
  });

  testWidgets('estando ya en Búsqueda, pulsar la caja también enfoca', (
    WidgetTester tester,
  ) async {
    final GoRouter router = await pumpDesktopApp(tester);
    router.go(Routes.search);
    await tester.pumpAndSettle();

    await tester.tap(find.text(AppStrings.desktopSearchHint));
    await tester.pumpAndSettle();

    expect(titleBarSearchHasFocus(tester), isTrue);
  });
}
