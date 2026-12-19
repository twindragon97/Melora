// Defecto: en móvil el toast lo pintaba `MobileShell`, pero
// el editor de playlist, el reproductor, la cola y la importación de Spotify
// se montan fuera del shell (`mobile_router.dart`), así que el toast se emitía
// y quedaba tapado: no se veía «This playlist changed somewhere else».
//
// Estas pruebas usan `MeloraApp` con el router real de cada shell (no rutas de
// juguete): lo que se prueba es el cableado de producción.

import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/data/api/lastfm_repository.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/melora_app.dart';
import 'package:melora_client/app/routing/routes.dart';
import 'package:melora_client/app/theme/app_spacing.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/data/api/handshake_repository.dart';
import 'package:melora_client/data/api/playlists_repository.dart';
import 'package:melora_client/data/api/recently_played_repository.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/recent_context.dart';
import 'package:melora_client/features/playlists/playlist_editor_screen.dart';
import 'package:melora_client/data/api/downloads_repository.dart';
import 'package:melora_client/data/api/downloads_responses.dart';
import 'package:melora_client/state/server_downloads_controller.dart';
import 'package:melora_client/state/external_download_controller.dart';
import 'package:melora_client/state/import_controller.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/data/api/recommendation_providers_repository.dart'
    show RecommendationProvidersUnavailable;
import 'package:melora_client/state/recommendation_providers_provider.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';

import '../support/quiet_downloads_sync.dart';
import '../support/realtime_fakes.dart' show StoppedRealtimeChannel;
import '../support/fake_auth_repository.dart';
import '../support/fake_handshake_repository.dart';
import '../support/fake_lastfm_repository.dart';
import '../support/fake_playlists_repository.dart';
import '../support/fake_record_store.dart';
import '../support/fake_token_store.dart';

const String _playlistId = 'pl-1';
const String _message = 'toast-de-prueba';

/// Alto de pantalla del móvil de prueba y distancia del toast a su borde
/// inferior (`mobile_toast_host.dart`), que es la que tenía dentro del shell.
const double _mobileHeight = 915;

/// Home pide «escuchado hace poco» al montarse; sin este doble saldría a la
/// red real y dejaría un temporizador pendiente.
class _EmptyRecentlyPlayedRepository implements RecentlyPlayedRepository {
  @override
  Future<RecentlyPlayedResult> fetch({required String baseUrl}) async =>
      const RecentlyPlayedSuccess(<RecentContext>[]);
}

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

/// Arranca `MeloraApp` con sesión iniciada y espera a que la portada deje
/// paso a Home. Devuelve el contenedor y el router real de la app.
Future<(ProviderContainer, GoRouter)> _pumpApp(
  WidgetTester tester, {
  required MeloraShell shell,
}) async {
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = shell == MeloraShell.mobile
      ? const Size(412, _mobileHeight)
      : const Size(1440, 900);
  addTearDown(tester.view.reset);

  final ProviderContainer container = ProviderContainer(
    overrides: [
      ...quietDownloadsSync,
      realtimeChannelControllerProvider.overrideWith(
        StoppedRealtimeChannel.new,
      ),
      platformOverrideProvider.overrideWithValue(shell),
      playbackSchedulerProvider.overrideWithValue((_, _) {}),
      recommendationProvidersProvider.overrideWith(
        (Ref ref) async => const RecommendationProvidersUnavailable(),
      ),
      toastSchedulerProvider.overrideWithValue((_, _) {}),
      downloadTickSchedulerProvider.overrideWithValue((_, _) => () {}),
      serverDownloadsPollSchedulerProvider.overrideWithValue((_, _) {}),
      downloadRowsRepositoryProvider.overrideWithValue(_NoRows()),
      importSchedulerProvider.overrideWithValue((_, _) {}),
      lastFmRepositoryProvider.overrideWithValue(FakeLastFmRepository()),
      handshakeRepositoryProvider.overrideWithValue(
        FakeHandshakeRepository(alwaysSucceedingHandshakeHandler),
      ),
      authRepositoryProvider.overrideWithValue(
        alwaysSucceedingAuthRepository(),
      ),
      tokenStoreProvider.overrideWithValue(FakeTokenStore()),
      listenOutboxStoreProvider.overrideWithValue(FakeRecordStore()),
      recentlyPlayedRepositoryProvider.overrideWithValue(
        _EmptyRecentlyPlayedRepository(),
      ),
      playlistsRepositoryProvider.overrideWithValue(
        FakePlaylistsRepository(
          seed: <PlaylistSummary>[
            FakePlaylistsRepository.summary(_playlistId, name: 'Gym mix'),
          ],
        ),
      ),
    ],
  );
  addTearDown(container.dispose);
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

  await tester.pumpWidget(
    UncontrolledProviderScope(container: container, child: const MeloraApp()),
  );
  await tester.pump(const Duration(seconds: 3));
  final GoRouter router = GoRouter.of(
    tester.element(find.byType(Navigator).first),
  );
  return (container, router);
}

Future<void> _pushAndPump(
  WidgetTester tester,
  GoRouter router,
  String location,
) async {
  router.push<void>(location);
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 500));
}

/// Borde inferior de la tarjeta del toast en pantalla.
double _toastBottom(WidgetTester tester) => tester
    .getRect(
      find
          .ancestor(of: find.text(_message), matching: find.byType(Container))
          .first,
    )
    .bottom;

void main() {
  setUpAll(_loadFonts);

  group('móvil', () {
    testWidgets('dentro del shell (Home) sale una sola vez, en su sitio', (
      WidgetTester tester,
    ) async {
      final (ProviderContainer container, _) = await _pumpApp(
        tester,
        shell: MeloraShell.mobile,
      );

      container.read(toastControllerProvider.notifier).show(_message);
      await tester.pump();

      expect(find.text(_message), findsOneWidget);
      expect(
        _toastBottom(tester),
        _mobileHeight - AppSpacing.mobileToastBottomOffset,
      );
    });

    testWidgets(
      'sobre el editor de playlist (fuera del shell) el toast se ve, en el '
      'mismo sitio que en Home',
      (WidgetTester tester) async {
        final (ProviderContainer container, GoRouter router) = await _pumpApp(
          tester,
          shell: MeloraShell.mobile,
        );
        await _pushAndPump(tester, router, Routes.playlistEdit(_playlistId));
        expect(find.byType(PlaylistEditScreen), findsOneWidget);

        container.read(toastControllerProvider.notifier).show(_message);
        await tester.pump();

        expect(find.text(_message), findsOneWidget);
        expect(
          _toastBottom(tester),
          _mobileHeight - AppSpacing.mobileToastBottomOffset,
        );
      },
    );

    testWidgets('sobre el reproductor (fuera del shell) el toast se ve', (
      WidgetTester tester,
    ) async {
      final (ProviderContainer container, GoRouter router) = await _pumpApp(
        tester,
        shell: MeloraShell.mobile,
      );
      await _pushAndPump(tester, router, Routes.player);

      container.read(toastControllerProvider.notifier).show(_message);
      await tester.pump();

      expect(find.text(_message), findsOneWidget);
    });
  });

  group('escritorio', () {
    testWidgets('con el editor de playlist abierto el toast se ve una vez', (
      WidgetTester tester,
    ) async {
      final (ProviderContainer container, GoRouter router) = await _pumpApp(
        tester,
        shell: MeloraShell.desktop,
      );
      await _pushAndPump(tester, router, Routes.playlistEdit(_playlistId));
      expect(find.byType(PlaylistEditScreen), findsOneWidget);

      container.read(toastControllerProvider.notifier).show(_message);
      await tester.pump();

      expect(find.text(_message), findsOneWidget);
    });
  });
}

/// El shell escucha la insignia de Descargas, que lee `view=summary`: sin esto la
/// prueba abriría una petición real y dejaría un temporizador de Dio vivo.
class _NoRows implements DownloadRowsRepository {
  @override
  Future<DownloadSummaryResult> listDownloadSummary({
    required String baseUrl,
  }) async => const DownloadSummarySuccess(DownloadRowsSummary());

  @override
  Future<DownloadListResult> listDownloadRows({
    required String baseUrl,
  }) async => const DownloadListSuccess(
    DownloadListResponse(items: <DownloadInfoResponse>[]),
  );
}
