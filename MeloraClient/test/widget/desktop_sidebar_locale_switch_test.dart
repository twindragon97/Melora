// M30: los rótulos de «Administration» de la barra lateral de escritorio
// siguen el idioma activo. Regresión: una lista de nivel superior los congelaba
// en el idioma de la primera lectura y un cambio en Ajustes no los repintaba.
library;

import 'package:flutter/material.dart';
import 'package:flutter_localizations/flutter_localizations.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/playlists_repository.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/features/shell/desktop_sidebar.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/locale_scope.dart';
import 'package:melora_client/ui/strings/app_catalog.dart';

import '../support/fake_playlists_repository.dart';
import '../support/quiet_downloads_sync.dart';

const Set<Permission> _admin = <Permission>{
  Permission.libraryRead,
  Permission.playbackUse,
  Permission.downloadsRequest,
  Permission.usersRead,
  Permission.downloadsQueueRead,
  Permission.auditRead,
};

class _AdminSession extends SessionController {
  @override
  SessionState build() => SessionState(
    phase: ConnectionPhase.authenticated,
    server: const ServerInfo(
      serverName: 'Melora',
      url: 'http://melora.test',
      productId: 'melora',
      apiVersion: 'v1',
      minimumClientVersion: '1.0.0',
      authenticationRequired: true,
      serverVersion: '1.4.0',
      serverFeatures: <String>[],
    ),
    user: User(
      id: 'u-joel',
      username: 'joel',
      displayName: 'Joel',
      email: 'joel@melora.test',
      role: Role.owner,
      permissions: _admin,
      avatarArtworkId: null,
      memberSince: DateTime.utc(2026),
      trackCount: 0,
    ),
    permissions: _admin,
    rememberDevice: false,
    activeSessions: const [],
  );

  @override
  Future<void> refreshActiveSessions() async {}
}

void main() {
  tearDown(() => AppCatalog.activate(AppLocale.english));

  testWidgets('cambiar el idioma con la barra ya construida repinta '
      'los rótulos de administración', (tester) async {
    tester.view.physicalSize = const Size(1440, 1000);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);

    final ValueNotifier<Locale> locale = ValueNotifier<Locale>(
      const Locale('en'),
    );
    addTearDown(locale.dispose);

    final GoRouter router = GoRouter(
      routes: <RouteBase>[
        GoRoute(
          path: '/:page(.*)',
          builder: (BuildContext context, GoRouterState state) => Scaffold(
            body: Row(
              children: <Widget>[
                DesktopSidebar(location: state.uri.path, compact: false),
                const Expanded(child: SizedBox()),
              ],
            ),
          ),
        ),
      ],
    );
    addTearDown(router.dispose);

    final ProviderContainer container = ProviderContainer(
      overrides: [
        ...quietDownloadsSync,
        platformOverrideProvider.overrideWithValue(MeloraShell.desktop),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        toastSchedulerProvider.overrideWithValue((_, _) {}),
        playlistsRepositoryProvider.overrideWithValue(
          FakePlaylistsRepository(),
        ),
        sessionControllerProvider.overrideWith(_AdminSession.new),
      ],
    );
    addTearDown(container.dispose);

    await tester.pumpWidget(
      UncontrolledProviderScope(
        container: container,
        child: ValueListenableBuilder<Locale>(
          valueListenable: locale,
          builder: (BuildContext context, Locale value, Widget? _) =>
              MaterialApp.router(
                theme: MeloraTheme.desktop(),
                locale: value,
                supportedLocales: supportedAppLocales,
                localizationsDelegates: GlobalMaterialLocalizations.delegates,
                builder: (BuildContext context, Widget? navigator) =>
                    LocaleScope(child: navigator!),
                routerConfig: router,
              ),
        ),
      ),
    );
    await tester.pumpAndSettle();

    expect(find.text('Audit log'), findsOneWidget);
    expect(find.text('Registro de auditoría'), findsNothing);

    locale.value = const Locale('es');
    await tester.pumpAndSettle();

    expect(find.text('Registro de auditoría'), findsOneWidget);
    expect(find.text('Audit log'), findsNothing);
  });
}
