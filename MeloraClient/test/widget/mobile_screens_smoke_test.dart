// Humo de las pantallas móviles rehechas desde el prototipo: cada una se
// construye con sesión iniciada en un móvil de 412×915 sin excepciones ni
// desbordamientos, y enseña su título.

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/admin_invitations_repository.dart';
import 'package:melora_client/data/api/admin_downloads_queue_repository.dart';
import 'package:melora_client/data/api/admin_duplicates_repository.dart';
import 'package:melora_client/data/api/admin_users_repository.dart';
import 'package:melora_client/data/api/lastfm_repository.dart';
import 'package:melora_client/data/api/personalization_settings_repository.dart';
import 'package:melora_client/data/api/admin_providers_repository.dart';
import 'package:melora_client/data/api/server_stats_repository.dart';
import 'package:melora_client/data/api/server_settings_repository.dart';
import 'package:melora_client/data/api/server_storage_repository.dart';
import 'package:melora_client/data/api/lastfm_cache_repository.dart';
import 'package:melora_client/data/api/backup_status_repository.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/features/admin/admin_screen.dart';
import 'package:melora_client/features/lastfm/lastfm_screen.dart';
import 'package:melora_client/features/player/player_screen.dart';
import 'package:melora_client/features/player/queue_screen.dart';
import 'package:melora_client/features/playlists/playlist_editor_screen.dart';
import 'package:melora_client/features/profile/profile_screen.dart';
import 'package:melora_client/features/settings/settings_screen.dart';
import 'package:melora_client/features/spotify_import/spotify_import_screen.dart';
import 'package:melora_client/state/catalog_controller.dart';
import 'package:melora_client/state/external_download_controller.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/state/queue_controller.dart';
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/data/api/handshake_repository.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_catalog.dart';
import 'package:melora_client/ui/strings/app_strings.dart';
import 'package:melora_client/ui/strings/spanish.dart';

import '../support/admin_queue_fixtures.dart' show QueueChannelController;
import '../support/fake_auth_repository.dart';
import '../support/fake_handshake_repository.dart';
import '../support/fake_lastfm_repository.dart';
import '../support/fake_personalization_settings_repository.dart';
import '../support/fake_library_saves_repository.dart';
import '../support/fake_server_stats_repository.dart';
import '../support/fake_server_status_repositories.dart';
import '../support/fake_token_store.dart';

class _NoUsersRepository extends AdminUsersRepository {
  _NoUsersRepository() : super(Dio());

  @override
  Future<AdminUsersResult> fetchUsers({required String baseUrl}) async =>
      const AdminUsersLoaded(<AdminUserSummary>[]);
}

class _NoProvidersRepository implements AdminProvidersRepository {
  @override
  Future<ProviderTestOutcome> testProvider({
    required String baseUrl,
    required ProviderKind kind,
  }) async => const ProviderTestUnreachable();

  @override
  Future<AdminProvidersResult> fetchProviders({
    required String baseUrl,
  }) async => const AdminProvidersFailure();
}

class _NoQueueRepository extends AdminDownloadsQueueRepository {
  _NoQueueRepository() : super(Dio());

  @override
  Future<AdminDownloadsQueueResult> fetchQueue({
    required String baseUrl,
    required bool register,
  }) async => const AdminDownloadsQueueUnavailable();
}

class _NoInvitationsRepository extends AdminInvitationsRepository {
  _NoInvitationsRepository() : super(Dio());

  @override
  Future<PendingInvitationsResult> fetchPending({
    required String baseUrl,
  }) async => const PendingInvitationsLoaded(<PendingInvitation>[]);
}

/// Sin override, el recuento de «Duplicates» del perfil (un Owner tiene
/// `catalog.correct`) iba a la red con un `Dio` real y dejaba su temporizador
/// de conexión vivo al desmontar el árbol.
int _duplicatesFetches = 0;

class _NoDuplicatesRepository extends AdminDuplicatesRepository {
  _NoDuplicatesRepository() : super(Dio());

  @override
  Future<DuplicatesPageResult> fetchTrackPairs({
    required String baseUrl,
    String? cursor,
    int limit = 25,
  }) async {
    _duplicatesFetches++;
    return const DuplicatesPageLoaded(
      pairs: <DuplicatePair>[],
      nextCursor: null,
      total: 4,
    );
  }

  // El recuento suma artistas (C9); con total 0 el número sigue siendo el de
  // pistas.
  @override
  Future<DuplicatesPageResult> fetchArtistPairs({
    required String baseUrl,
    String? cursor,
    int limit = 25,
  }) async => const DuplicatesArtistPageLoaded(
    pairs: <DuplicateArtistPair>[],
    nextCursor: null,
    total: 0,
  );
}

Future<ProviderContainer> _signedIn({Role role = Role.owner}) async {
  final ProviderContainer container = ProviderContainer(
    overrides: [
      platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
      serverStatsRepositoryProvider.overrideWithValue(
        FakeServerStatsRepository(),
      ),
      adminProvidersRepositoryProvider.overrideWithValue(
        _NoProvidersRepository(),
      ),
      // Storage y su subtítulo del perfil piden disco y caché de Last.fm.
      serverStorageRepositoryProvider.overrideWithValue(
        FakeServerStorageRepository(),
      ),
      lastfmCacheRepositoryProvider.overrideWithValue(
        FakeLastfmCacheRepository(),
      ),
      backupStatusRepositoryProvider.overrideWithValue(
        FakeBackupStatusRepository(),
      ),
      serverSettingsRepositoryProvider.overrideWithValue(
        FakeServerSettingsRepository(),
      ),
      // Sin tiempo real: los temporizadores no deben quedar pendientes al
      // terminar el test.
      playbackSchedulerProvider.overrideWithValue((_, _) {}),
      toastSchedulerProvider.overrideWithValue((_, _) {}),
      // El corazón del reproductor pide `contains` al cambiar de pista (M10 C3).
      librarySavesRepositoryProvider.overrideWithValue(
        FakeLibrarySavesRepository(),
      ),
      downloadTickSchedulerProvider.overrideWithValue((_, _) => () {}),
      // La pantalla de la cola escucha el canal; el real deja temporizadores.
      realtimeChannelControllerProvider.overrideWith(
        QueueChannelController.new,
      ),
      // La lista de cuentas es real (M24a-2 C1): sin doble pediría a la red.
      adminUsersRepositoryProvider.overrideWithValue(_NoUsersRepository()),
      adminDuplicatesRepositoryProvider.overrideWithValue(
        _NoDuplicatesRepository(),
      ),
      // Y con la cola del servidor (M24c-1a C1a).
      adminDownloadsQueueRepositoryProvider.overrideWithValue(
        _NoQueueRepository(),
      ),
      // Igual con las invitaciones pendientes (M24a-3 C1).
      adminInvitationsRepositoryProvider.overrideWithValue(
        _NoInvitationsRepository(),
      ),
      lastFmRepositoryProvider.overrideWithValue(FakeLastFmRepository()),
      personalizationSettingsRepositoryProvider.overrideWithValue(
        FakePersonalizationSettingsRepository(),
      ),
      handshakeRepositoryProvider.overrideWithValue(
        FakeHandshakeRepository(alwaysSucceedingHandshakeHandler),
      ),
      authRepositoryProvider.overrideWithValue(
        alwaysSucceedingAuthRepository(role: role),
      ),
      // M4 paso 8: `signIn` ahora persiste el refresh token en `TokenStore`.
      // Sin este doble, `testWidgets` enruta la llamada real a
      // `flutter_secure_storage` a un canal de plataforma sin mock, que en
      // este binding no falla rápido -- se queda sin resolver, y
      // `_isSubmitting`/el spinner de `PrimaryButton` no se apagan nunca.
      tokenStoreProvider.overrideWithValue(FakeTokenStore()),
    ],
  );
  // `signIn` ya no acepta sesión sin `server` conectado (B1, revisión M3):
  // `connect` primero, con el mismo doble de handshake de arriba.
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
  return container;
}

Future<void> _pump(
  WidgetTester tester,
  ProviderContainer container,
  Widget screen,
) async {
  tester.view.physicalSize = const Size(412, 915);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    UncontrolledProviderScope(
      container: container,
      child: MaterialApp(theme: MeloraTheme.mobile(), home: screen),
    ),
  );
  await tester.pump();
}

void main() {
  final Map<String, (Widget, String)> screens = <String, (Widget, String)>{
    'Profile': (const ProfileScreen(), AppStrings.profileEditProfile),
    'Settings': (const SettingsScreen(), AppStrings.navSettings),
    'Edit profile': (
      const SettingsSectionScreen(section: 'profile'),
      AppStrings.profileEditProfile,
    ),
    'Account': (
      const SettingsSectionScreen(section: 'account'),
      AppStrings.accountSessions.toUpperCase(),
    ),
    'Appearance': (
      const SettingsSectionScreen(section: 'appearance'),
      AppStrings.appearanceReducedMotion,
    ),
    'Notifications': (
      const SettingsSectionScreen(section: 'notifications'),
      AppStrings.notificationsServerProblems,
    ),
    'Privacy': (
      const SettingsSectionScreen(section: 'privacy'),
      AppStrings.privacyPrivateSession,
    ),
    'Help': (
      const SettingsSectionScreen(section: 'help'),
      AppStrings.helpLicenses,
    ),
    'Demo states': (
      const SettingsSectionScreen(section: 'demo-states'),
      AppStrings.settingsDemoStates,
    ),
    'Admin users': (
      const AdminScreen(section: 'users'),
      AppStrings.adminUsersTitle,
    ),
    'Admin queue': (
      const AdminScreen(section: 'queue'),
      AppStrings.adminQueueTitle,
    ),
    'Admin storage': (
      const AdminScreen(section: 'storage'),
      AppStrings.adminStorageTitle,
    ),
    'Admin sources': (
      const AdminScreen(section: 'providers'),
      AppStrings.adminProvidersTitle,
    ),
    'Last.fm': (const LastFmScreen(), AppStrings.lastFmConnectTitle),
    'Spotify import': (
      const SpotifyImportScreen(),
      AppStrings.spotifyImportTitle,
    ),
    'Create playlist': (
      const PlaylistCreateScreen(),
      AppStrings.playlistNameLabel.toUpperCase(),
    ),
  };

  for (final MapEntry<String, (Widget, String)> entry in screens.entries) {
    testWidgets('${entry.key} se construye sin errores', (
      WidgetTester tester,
    ) async {
      await _pump(tester, await _signedIn(), entry.value.$1);
      expect(tester.takeException(), isNull);
      expect(find.text(entry.value.$2), findsWidgets);
    });
  }

  // M30 idioma: misma pasada en español para medir desbordes de diseño. Los
  // textos esperados están resueltos en inglés, así que aquí solo se exige
  // que monte sin excepciones (un RenderFlex desbordado lanza).
  group('en español', () {
    setUp(() => AppCatalog.activate(AppLocale.spanish));
    tearDown(() {
      AppCatalog.activate(AppLocale.english);
      AppCatalog.replaceSpanish(spanishTable);
    });

    for (final MapEntry<String, (Widget, String)> entry in screens.entries) {
      testWidgets('${entry.key} se construye sin errores', (
        WidgetTester tester,
      ) async {
        await _pump(tester, await _signedIn(), entry.value.$1);
        expect(tester.takeException(), isNull);
      });
    }
  });

  testWidgets('Appearance explica qué hace Reduced motion', (
    WidgetTester tester,
  ) async {
    await _pump(
      tester,
      await _signedIn(),
      const SettingsSectionScreen(section: 'appearance'),
    );
    expect(find.text(AppStrings.appearanceReducedMotion), findsOneWidget);
    expect(find.text(AppStrings.appearanceReducedMotionSub), findsOneWidget);
  });

  testWidgets('Profile de un Owner pide el recuento de duplicados al abrirse', (
    WidgetTester tester,
  ) async {
    _duplicatesFetches = 0;
    await _pump(tester, await _signedIn(), const ProfileScreen());
    await tester.pump();
    expect(_duplicatesFetches, 1);
    expect(find.text('4 possible duplicates'), findsOneWidget);
  });

  group('reproductor y cola con una pista sonando', () {
    Future<ProviderContainer> playing() async {
      final ProviderContainer container = await _signedIn();
      final List<String> available = container
          .read(catalogControllerProvider)
          .globalAvailability
          .entries
          .where(
            (MapEntry<String, Availability> e) =>
                e.value == Availability.available,
          )
          .map((MapEntry<String, Availability> e) => e.key)
          .take(3)
          .toList();
      container
          .read(queueControllerProvider.notifier)
          .setQueue(available, fromLabel: 'Rock Classics');
      container
          .read(playbackControllerProvider.notifier)
          .playTrack(available[0]);
      return container;
    }

    testWidgets('Player', (WidgetTester tester) async {
      await _pump(tester, await playing(), const PlayerScreen());
      expect(tester.takeException(), isNull);
      expect(
        find.text(AppStrings.playerNowPlaying.toUpperCase()),
        findsOneWidget,
      );
      expect(find.text(AppStrings.playerQueue), findsOneWidget);
    });

    // Regresión: en un móvil bajo la portada a todo el ancho empujaba los
    // controles fuera de la pantalla.
    testWidgets('Player cabe en un móvil pequeño de 360×640', (
      WidgetTester tester,
    ) async {
      await _pump(tester, await playing(), const PlayerScreen());
      tester.view.physicalSize = const Size(360, 640);
      await tester.pump();
      expect(tester.takeException(), isNull);
      expect(find.text(AppStrings.playerQueue), findsOneWidget);
    });

    testWidgets('Queue', (WidgetTester tester) async {
      await _pump(tester, await playing(), const QueueScreen());
      expect(tester.takeException(), isNull);
      expect(find.text(AppStrings.queueNextUp.toUpperCase()), findsOneWidget);
      expect(find.text('Rock Classics'), findsOneWidget);
    });
  });

  group(
    'reproductor y cola: pista real que el catálogo simulado no conoce',
    () {
      // Regresión: `player_screen.dart` y `queue_screen.dart` resolvían la
      // pista "sonando ahora" solo contra `CatalogController` (el catálogo
      // simulado de M0), que nunca conoce una pista real del servidor. El
      // resultado era `track == null` y el estado vacío ("Nothing is playing
      // right now") con una pista de verdad sonando -- confirmado en
      // dispositivo con `dumpsys media.audio_flinger` mostrando la posición
      // avanzando mientras la pantalla decía que no sonaba nada. Mismo
      // criterio que D-122: usar `playback.track` primero, el catálogo
      // simulado solo como respaldo.
      const Track serverOnlyTrack = Track(
        id: 'server-track-not-in-mock-catalog',
        title: 'Server Only Song',
        artistId: 'server-artist-1',
        artistName: 'Server Artist',
        albumId: 'server-album-1',
        albumName: 'Server Album',
        duration: Duration(minutes: 3),
        artworkId: 'server-track-not-in-mock-catalog',
        trackNumber: 1,
        isExplicit: false,
        variantKey: 'lossless',
      );

      Future<ProviderContainer> playingServerOnlyTrack() async {
        final ProviderContainer container = await _signedIn();
        container.read(queueControllerProvider.notifier).setQueue(<String>[
          serverOnlyTrack.id,
        ], fromLabel: 'Server');
        container
            .read(playbackControllerProvider.notifier)
            .playTrack(serverOnlyTrack.id, track: serverOnlyTrack);
        return container;
      }

      testWidgets(
        'Player dibuja título y artista en vez de "Nothing is playing"',
        (WidgetTester tester) async {
          await _pump(
            tester,
            await playingServerOnlyTrack(),
            const PlayerScreen(),
          );
          expect(tester.takeException(), isNull);
          expect(find.text(AppStrings.playerNothingPlaying), findsNothing);
          expect(find.text(serverOnlyTrack.title), findsOneWidget);
          expect(find.text(serverOnlyTrack.artistName), findsOneWidget);
        },
      );

      testWidgets('Queue dibuja la pista "sonando ahora"', (
        WidgetTester tester,
      ) async {
        await _pump(
          tester,
          await playingServerOnlyTrack(),
          const QueueScreen(),
        );
        expect(tester.takeException(), isNull);
        expect(find.text(serverOnlyTrack.title), findsOneWidget);
        expect(find.text(serverOnlyTrack.artistName), findsOneWidget);
      });
    },
  );

  testWidgets('un oyente no ve el bloque de administración del perfil', (
    WidgetTester tester,
  ) async {
    // Los permisos llegan de `/me/bootstrap`, como en producción. Antes
    // esta prueba forzaba el rol por detrás con `overrideRole`, que era
    // andamiaje de M0: comprobaba que la pantalla reacciona a un estado que
    // la app se inventaba, no al que le manda el servidor.
    final ProviderContainer container = await _signedIn(role: Role.listener);
    await _pump(tester, container, const ProfileScreen());
    expect(find.text(AppStrings.profileAdminTitle), findsNothing);
  });

  testWidgets('los ajustes eliminados por decisión no existen (§9.4)', (
    WidgetTester tester,
  ) async {
    final ProviderContainer container = await _signedIn();
    for (final String section in <String>[
      'profile',
      'privacy',
      'notifications',
    ]) {
      await _pump(tester, container, SettingsSectionScreen(section: section));
      expect(find.text('Visible to other accounts'), findsNothing);
      expect(find.text('Share what I play'), findsNothing);
      expect(find.text('New release from artists you follow'), findsNothing);
    }
    await _pump(tester, container, const SettingsScreen());
    expect(find.textContaining('FLAC'), findsNothing);
    expect(find.text('Keep offline copies'), findsNothing);
  });

  testWidgets('el selector de idioma solo está en Appearance', (
    WidgetTester tester,
  ) async {
    final ProviderContainer container = await _signedIn();
    await _pump(tester, container, const SettingsScreen());
    expect(find.text(AppStrings.settingsLanguage), findsNothing);
    await _pump(
      tester,
      container,
      const SettingsSectionScreen(section: 'appearance'),
    );
    expect(find.text(AppStrings.settingsLanguage), findsOneWidget);
  });

  testWidgets('"Download finished" solo está en Notifications', (
    WidgetTester tester,
  ) async {
    final ProviderContainer container = await _signedIn();
    await _pump(tester, container, const SettingsScreen());
    expect(find.text(AppStrings.notificationsDownloadFinished), findsNothing);
    await _pump(
      tester,
      container,
      const SettingsSectionScreen(section: 'notifications'),
    );
    expect(find.text(AppStrings.notificationsDownloadFinished), findsOneWidget);
  });

  group('M5 §5: a quien no puede, la pantalla no le cuenta qué hay detrás', () {
    // Es el TEST M5-C del paquete del owner, que él no pudo ejecutar
    // precisamente porque a un oyente **no se le muestra el acceso**. La
    // comprobación tenía que existir igual: que no haya puerta visible no
    // significa que no haya puerta.
    //
    // Y no se puede comprobar contra el servidor, porque en M5 **ninguna
    // ruta exige todavía un permiso**: los endpoints administrativos son
    // M24a en adelante. Lo que hay que verificar hoy es la pantalla.
    for (final String section in <String>[
      'users',
      'queue',
      'storage',
      'providers',
    ]) {
      testWidgets('un oyente que llega a /admin/$section ve la pantalla '
          'restringida', (WidgetTester tester) async {
        final ProviderContainer container = await _signedIn(
          role: Role.listener,
        );

        await _pump(tester, container, AdminScreen(section: section));

        expect(find.text(AppStrings.restrictedStateTitle), findsOneWidget);
      });
    }

    testWidgets('y el texto no nombra lo que hay al otro lado', (
      WidgetTester tester,
    ) async {
      // ADR-0006 §2: una denegación no revela de más. Decirle a quien no
      // puede entrar qué se está perdiendo es darle el mapa de la
      // instancia.
      final ProviderContainer container = await _signedIn(role: Role.listener);

      await _pump(tester, container, const AdminScreen(section: 'users'));

      for (final String filtrado in <String>[
        'Users and access',
        'Invite a user',
        'Storage',
        'Providers',
      ]) {
        expect(find.textContaining(filtrado), findsNothing, reason: filtrado);
      }
    });

    testWidgets('y el Owner sí entra', (WidgetTester tester) async {
      // Sin esto, la prueba de arriba pasaría igual con la pantalla rota
      // para todo el mundo.
      final ProviderContainer container = await _signedIn(role: Role.owner);

      await _pump(tester, container, const AdminScreen(section: 'users'));

      expect(find.text(AppStrings.restrictedStateTitle), findsNothing);
    });
  });
}
