// Pruebas de `SessionController` (bloque B3a): mapeo del handshake real
// (M2, `docs/specifications/m2-handshake.md` §3.2), `detectSecurity` (D-48),
// login correcto/incorrecto, `signOut` y gestión de sesiones activas (D-28),
// el panel de demostración (retirado en M5).
//
// `connect` habla con `HandshakeRepository`, así que todas estas pruebas le
// inyectan un doble (`FakeHandshakeRepository`, `test/support/`): nunca
// dependen de que haya un servidor levantado.

import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:audio_service/audio_service.dart' hide PlaybackState;
import 'package:dio/dio.dart';
import 'package:flutter/painting.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/api_client.dart';
import 'package:melora_client/data/api/api_error.dart';
import 'package:melora_client/data/api/artwork_bytes_client.dart';
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/data/api/external_download_repository.dart';
import 'package:melora_client/data/api/handshake_repository.dart';
import 'package:melora_client/data/api/handshake_result.dart';
import 'package:melora_client/data/api/bootstrap_result.dart';
import 'package:melora_client/data/api/login_result.dart';
import 'package:melora_client/data/api/matching_repository.dart';
import 'package:melora_client/data/api/mixes_repository.dart';
import 'package:melora_client/data/api/matching_responses.dart';
import 'package:melora_client/data/api/refresh_response.dart';
import 'package:melora_client/data/api/refresh_result.dart';
import 'package:melora_client/data/api/session_list_response.dart';
import 'package:melora_client/data/api/session_management_result.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/server_artwork.dart';
import 'package:melora_client/domain/track.dart' show PlaybackState, Track;
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/playback/media_session/media_session_providers.dart';
import 'package:melora_client/playback/media_session/melora_audio_handler.dart';
import 'package:melora_client/state/artwork_store.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/mock/mock_users.dart';
import 'package:melora_client/domain/lastfm.dart';
import 'package:melora_client/state/artwork_providers.dart';
import 'package:melora_client/state/artwork_ticket_renewer.dart';
import 'package:melora_client/data/api/artwork_tickets.dart';
import 'package:melora_client/state/artwork_tickets_provider.dart';
import 'package:melora_client/ui/artwork_provider.dart';
import 'package:melora_client/state/external_download_controller.dart';
import 'package:melora_client/data/api/lastfm_repository.dart';
import 'package:melora_client/state/lastfm_controller.dart';
import 'package:melora_client/state/mixes_providers.dart';
import 'package:melora_client/state/needs_pick_controller.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/real_audio_playback_provider.dart';
import 'package:melora_client/state/private_session_controller.dart';
import 'package:melora_client/state/search_query_controller.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/session_ending.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/state/ui_flags_controller.dart';
import 'package:melora_client/ui/strings/app_catalog.dart';
import 'package:melora_client/ui/strings/app_strings.dart';
import 'package:melora_client/ui/strings/spanish.dart';

import '../support/fake_auth_repository.dart';
import '../support/fake_external_download_repository.dart';
import '../support/fake_handshake_repository.dart';
import '../support/fake_lastfm_repository.dart';
import '../support/realtime_fakes.dart' show StoppedRealtimeChannel;
import '../support/fake_real_audio_playback.dart';
import '../support/fake_token_store.dart';

/// Reemplaza a `mock_users.currentUserSessions` (retirado en M4 paso 8: la
/// lista real viene de `GET /me/sessions`, no de un mock en memoria). Misma
/// forma -- tres dispositivos, uno `isCurrent` -- para que las pruebas de
/// gestión de sesiones (D-28) sigan teniendo con qué trabajar.
List<SessionListItemResponse> _threeSessions() {
  final DateTime now = DateTime.utc(2026, 9, 25);
  return <SessionListItemResponse>[
    SessionListItemResponse(
      id: 'session-pixel-9',
      deviceName: 'Joel – Pixel 9',
      platform: 'Android',
      createdAt: now.subtract(const Duration(days: 120)),
      lastSeenAt: now.subtract(const Duration(minutes: 4)),
      rememberDevice: true,
      isCurrent: true,
    ),
    SessionListItemResponse(
      id: 'session-windows-pc',
      deviceName: 'Joel – Windows PC',
      platform: 'Windows',
      createdAt: now.subtract(const Duration(days: 200)),
      lastSeenAt: now.subtract(const Duration(hours: 20)),
      rememberDevice: true,
      isCurrent: false,
    ),
    SessionListItemResponse(
      id: 'session-ipad',
      deviceName: 'Joel – iPad',
      platform: 'iPadOS',
      createdAt: now.subtract(const Duration(days: 45)),
      lastSeenAt: now.subtract(const Duration(days: 6)),
      rememberDevice: false,
      isCurrent: false,
    ),
  ];
}

/// Servidor de sesiones de mentira, pero **con memoria**.
///
/// El doble anterior devolvía siempre la misma lista pasara lo que pasara,
/// así que revocar y volver a preguntar daba el estado de antes. Mientras el
/// controlador editaba su lista en memoria eso no se notaba; en cuanto pasó a
/// releer del servidor -- que es lo que pide §8.5 -- quedó claro que el doble
/// no modelaba nada. Un doble que no cambia de estado convierte "lo revoqué"
/// en una afirmación que nadie comprueba.
/// Sólo la primera lectura trae un mix: lo que quede en la caché tras salir es
/// del usuario anterior.
class _OneMixThenNone implements MixesRepository {
  int listCalls = 0;

  @override
  Future<MixesResult<List<MixSummary>>> listMixes({
    required String baseUrl,
  }) async {
    listCalls++;
    return MixesSuccess<List<MixSummary>>(
      listCalls == 1
          ? <MixSummary>[
              MixSummary(
                id: 'mix-1',
                kind: MixKind.daily,
                slot: 1,
                generatedAt: DateTime.utc(2026, 11, 3),
                itemCount: 25,
                artistNames: const <String>[],
              ),
            ]
          : <MixSummary>[],
    );
  }

  @override
  Future<MixesResult<HomeRecommendations>> homeRecommendations({
    required String baseUrl,
  }) async => const MixesSuccess<HomeRecommendations>(
    HomeRecommendations.empty,
  );

  @override
  dynamic noSuchMethod(Invocation invocation) =>
      throw UnimplementedError('${invocation.memberName}');
}

class _FakeSessionServer {
  _FakeSessionServer(this._items);

  List<SessionListItemResponse> _items;

  Future<SessionListResult> list({required String baseUrl}) async =>
      SessionListSuccess(
        SessionListResponse(items: List<SessionListItemResponse>.of(_items)),
      );

  Future<RevokeSessionResult> revokeOne({
    required String baseUrl,
    required String sessionId,
  }) async {
    _items = _items
        .where((SessionListItemResponse item) => item.id != sessionId)
        .toList();
    return const RevokeSessionSuccess();
  }

  Future<RevokeSessionsResult> revokeMany({
    required String baseUrl,
    required SessionRevokeScope scope,
  }) async {
    final int before = _items.length;
    _items = switch (scope) {
      SessionRevokeScope.others => _items
          .where((SessionListItemResponse item) => item.isCurrent)
          .toList(),
      SessionRevokeScope.all => <SessionListItemResponse>[],
    };
    return RevokeSessionsSuccess(before - _items.length);
  }
}

/// URL usada por defecto en las pruebas que no ejercitan el mapeo del
/// handshake en sí (login, sesiones, privacidad…): solo necesitan llegar a
/// `authRequired` de forma fiable.
const String _serverUrl = 'https://music.melora.io';

/// Credenciales de las pruebas que solo necesitan llegar a `authenticated`:
/// no son las de nadie, `FakeAuthRepository` no las compara con nada (el
/// código que decide "correcto" o "incorrecto" es del servidor real, no del
/// doble).
const String _username = 'joel';
const String _password = 'irrelevant-password';

/// Doble de `MatchingRepository` con una elección en vuelo (`chooseGate`) que
/// termina en un 409 `version_taken_by_other_track`.
class _GatedMatchingRepository implements MatchingRepository {
  _GatedMatchingRepository(this.chooseGate);

  final Completer<void> chooseGate;

  @override
  Future<ResolutionRequestResult> requestResolution({
    required String baseUrl,
    required String trackId,
  }) async => const ResolutionRequestSuccess(
    ResolutionRequestResponse(
      id: 'r1',
      state: 'needs_choice',
      needsYourPick: true,
    ),
  );

  @override
  Future<ResolutionReadResult> readResolution({
    required String baseUrl,
    required String resolutionId,
  }) async => ResolutionReadSuccess(
    ResolutionResponse(
      id: 'r1',
      trackId: 't1',
      state: 'needs_choice',
      targetTitle: 'Halcyon Drift',
      candidates: <MatchCandidateResponse>[
        for (final String id in <String>['aaaaaaaaaaa', 'bbbbbbbbbbb'])
          MatchCandidateResponse(
            videoId: id,
            title: 'Halcyon Drift',
            artists: const <String>['Nebula Choir'],
            albumTitle: null,
            durationSeconds: 150,
            isOfficialAudio: false,
            band: MatchBand.medium,
            degradations: const <String>[],
            discardReason: null,
          ),
      ],
      discarded: const <MatchCandidateResponse>[],
    ),
  );

  @override
  Future<ChoiceResult> choose({
    required String baseUrl,
    required String resolutionId,
    required String? videoId,
  }) async {
    await chooseGate.future;
    return const ChoiceFailure(
      MatchingErrorCode.versionTakenByOtherTrack,
      state: 'needs_choice',
    );
  }
}

ProviderContainer _containerWith(
  Future<HandshakeResult> Function(String baseUrl) handler, {
  LoginHandler? loginHandler,
  TokenStore? tokenStore,
  RefreshHandler? refreshHandler,
  LogoutHandler? logoutHandler,
  LogoutWithTokenHandler? logoutWithTokenHandler,
  BootstrapHandler? bootstrapHandler,
  ListSessionsHandler? sessionsHandler,
  RevokeSessionHandler? revokeSessionHandler,
  RevokeSessionsHandler? revokeSessionsHandler,
  FakeRealAudioPlayback? realAudioPlayback,
  FakeExternalDownloadRepository? externalDownloadRepository,
  MatchingRepository? matchingRepository,
  Future<void> Function()? artworkCacheClearer,
  List<Override> extraOverrides = const <Override>[],
}) {
  final _FakeSessionServer sessionServer = _FakeSessionServer(_threeSessions());
  return ProviderContainer(
    overrides: [
      realtimeChannelControllerProvider.overrideWith(StoppedRealtimeChannel.new),
      // Quien inicia sesión en estas pruebas tiene Last.fm vinculado.
      lastFmRepositoryProvider.overrideWithValue(
        FakeLastFmRepository()
          ..onStatus = () async =>
              const LastFmSuccess<LastFmStatus>(lastFmLinkedStatus),
      ),
      handshakeRepositoryProvider.overrideWithValue(
        FakeHandshakeRepository(handler),
      ),
      artworkCacheClearerProvider.overrideWithValue(
        artworkCacheClearer ?? () async {},
      ),
      if (realAudioPlayback != null)
        realAudioPlaybackProvider.overrideWithValue(realAudioPlayback),
      if (matchingRepository != null)
        matchingRepositoryProvider.overrideWithValue(matchingRepository),
      if (externalDownloadRepository != null)
        externalDownloadRepositoryProvider.overrideWithValue(
          externalDownloadRepository,
        ),
      authRepositoryProvider.overrideWithValue(
        FakeAuthRepository(
          loginHandler ??
              ({
                required String baseUrl,
                required String username,
                required String password,
                required bool rememberDevice,
                String? deviceName,
                String? platform,
                String? deviceId,
              }) async => LoginSuccess(buildLoginResponse()),
          refreshHandler: refreshHandler,
          logoutHandler: logoutHandler,
          logoutWithTokenHandler: logoutWithTokenHandler,
          bootstrapHandler: bootstrapHandler,
          listSessionsHandler: sessionsHandler ?? sessionServer.list,
          revokeSessionHandler: revokeSessionHandler ?? sessionServer.revokeOne,
          revokeSessionsHandler:
              revokeSessionsHandler ?? sessionServer.revokeMany,
        ),
      ),
      if (tokenStore != null) tokenStoreProvider.overrideWithValue(tokenStore),
      // D-301: salir borra estas claves. Sin plugin, la llamada al canal no se
      // resuelve dentro de `testWidgets` (reloj falso) y el cierre no termina.
      listenOutboxStoreProvider.overrideWithValue(_InertListenOutboxStore()),
      playlistViewSortStoreProvider.overrideWithValue(_InertPlaylistViewStore()),
      preferencesStoreProvider.overrideWithValue(_InertPreferencesStore()),
      likedViewSortStoreProvider.overrideWithValue(_InertLikedViewStore()),
      savedAlbumsViewStoreProvider.overrideWithValue(_InertAlbumsViewStore()),
      followedArtistsViewStoreProvider.overrideWithValue(
        _InertArtistsViewStore(),
      ),
      ...extraOverrides,
    ],
  );
}

class _InertListenOutboxStore extends ListenOutboxStore {
  @override
  Future<String?> readListenOutbox(String userId) async => null;

  @override
  Future<void> writeListenOutbox(String userId, String json) async {}

  @override
  Future<void> deleteListenOutbox(String userId) async {}
}

class _InertPlaylistViewStore extends PlaylistViewSortStore {
  @override
  Future<void> delete(String userId) async {}
}

class _InertPreferencesStore extends PreferencesStore {
  @override
  Future<String?> read(String? userId) async => null;

  @override
  Future<void> write(String? userId, String json) async {}

  @override
  Future<void> delete(String userId) async {}
}

class _InertLikedViewStore extends LikedViewSortStore {
  @override
  Future<void> delete(String userId) async {}
}

class _InertAlbumsViewStore extends SavedAlbumsViewStore {
  @override
  Future<void> delete(String userId) async {}
}

class _InertArtistsViewStore extends FollowedArtistsViewStore {
  @override
  Future<void> delete(String userId) async {}
}

/// `TokenStore` cuyo `clear()` espera a [release]: congela el cierre de sesión
/// en su primera espera.
class _HeldClearTokenStore extends FakeTokenStore {
  final Completer<void> _gate = Completer<void>();
  bool _isHolding = false;

  /// Hasta aquí `clear()` pasa: `signIn` ya vacía el almacén (M29 P7a).
  void hold() => _isHolding = true;

  void release() => _gate.complete();

  @override
  Future<TokenStoreClearResult> clear() async {
    if (_isHolding) {
      await _gate.future;
    }
    return super.clear();
  }
}

/// `TokenStore` cuyo `clear()` lanza una vez armado con [failOnClear].
class _FailingClearTokenStore extends FakeTokenStore {
  bool failOnClear = false;
  bool retainOnClear = false;

  @override
  Future<TokenStoreClearResult> clear() async {
    if (failOnClear) {
      throw StateError('clear fallido');
    }
    if (retainOnClear) {
      return TokenStoreClearResult.retained;
    }
    return super.clear();
  }
}

/// Toast cuyo `dismiss` lanza: simula una invalidación del reinicio que falla.
class _ThrowingDismissToast extends ToastController {
  @override
  void dismiss() => throw StateError('dismiss fallido');
}

/// Ficheros (también temporales) que hay en la caché de carátulas.
List<File> _artworkFilesIn(Directory directory) => directory.existsSync()
    ? directory.listSync(recursive: true).whereType<File>().toList()
    : <File>[];

/// Adaptador de Dio que apunta lo pedido y responde con [handler].
class _ArtworkAdapter implements HttpClientAdapter {
  _ArtworkAdapter(this.handler);

  final FutureOr<ResponseBody> Function(RequestOptions options) handler;
  final List<String> requested = <String>[];

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    requested.add(options.uri.toString());
    return handler(options);
  }

  @override
  void close({bool force = false}) {}
}

ServerArtwork _artworkWithTicket(String id, {required DateTime expiresAt}) =>
    ServerArtwork(
      artworkId: id,
      state: ServerArtworkState.available,
      urlTemplate: '/api/v1/media/artwork/$id/{profile}?ticket=old',
      expiresAt: expiresAt,
    );

Future<HandshakeResult> _authRequiredHandler(String baseUrl) async {
  return HandshakeResult.success(buildHandshakeResponse());
}

// ---- CF-6: controlador e interceptor reales juntos ------------------------

const String _otherServerUrl = 'https://other.example';
const String _probePath = '/api/v1/me/probe';

ResponseBody _tokenExpired401() => ResponseBody.fromString(
  jsonEncode(<String, dynamic>{
    'type': 'about:blank',
    'title': 'unauthorized',
    'status': 401,
    'detail': 'irrelevant',
    'code': 'auth.token_expired',
    'request_id': 'req-test',
  }),
  401,
  headers: <String, List<String>>{
    Headers.contentTypeHeader: <String>['application/problem+json'],
  },
);

ResponseBody _ok200() => ResponseBody.fromString(
  jsonEncode(<String, dynamic>{'ok': true}),
  200,
  headers: <String, List<String>>{
    Headers.contentTypeHeader: <String>[Headers.jsonContentType],
  },
);

RefreshResponse _refreshResponseFor(String access, String refresh) =>
    RefreshResponse(
      accessToken: access,
      tokenType: 'Bearer',
      expiresInSeconds: 900,
      refreshToken: refresh,
      refreshExpiresInSeconds: 7776000,
      sessionId: 'session-test',
    );

/// Login que entra como el usuario que devuelva [who] en ese momento, con
/// tokens reconocibles (`access-<who>`, `refresh-<who>`).
LoginHandler _loginAs(String Function() who) =>
    ({
      required String baseUrl,
      required String username,
      required String password,
      required bool rememberDevice,
      String? deviceName,
      String? platform,
      String? deviceId,
    }) async {
      final String user = who();
      return LoginSuccess(
        buildLoginResponse(
          userId: 'user-$user',
          username: user,
          accessToken: 'access-$user',
          refreshToken: 'refresh-$user',
        ),
      );
    };

/// Contenedor con el `SessionInterceptor` **real** sobre un `Dio` real cuyo
/// transporte es [transport]: la costura que ni las pruebas del interceptor
/// (contador de época falso) ni las del controlador (doble de `Dio`) cubren.
ProviderContainer _containerWithRealInterceptor({
  required FutureOr<ResponseBody> Function(RequestOptions options) transport,
  required RefreshHandler refreshHandler,
  required LoginHandler loginHandler,
  TokenStore? tokenStore,
  Future<BootstrapResult> Function(ProviderContainer container, String baseUrl)?
  bootstrap,
}) {
  late final ProviderContainer container;
  final Dio dio = createMeloraDio(platformName: 'windows')
    ..httpClientAdapter = _ArtworkAdapter(transport);
  container = _containerWith(
    _authRequiredHandler,
    tokenStore: tokenStore,
    loginHandler: loginHandler,
    refreshHandler: refreshHandler,
    bootstrapHandler: bootstrap == null
        ? null
        : ({required String baseUrl}) => bootstrap(container, baseUrl),
    extraOverrides: <Override>[sessionDioProvider.overrideWithValue(dio)],
  );
  return container;
}

/// Petición protegida por el `Dio` de sesión. Devuelve el error, si lo hay.
Future<DioException?> _probe(ProviderContainer c, String baseUrl) async {
  try {
    await c.read(sessionDioProvider).get<dynamic>('$baseUrl$_probePath');
    return null;
  } on DioException catch (error) {
    return error;
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  late ProviderContainer container;

  setUp(() {
    container = _containerWith(
      _authRequiredHandler,
      extraOverrides: <Override>[
        mixesRepositoryProvider.overrideWithValue(_OneMixThenNone()),
      ],
    );
    addTearDown(container.dispose);
  });

  SessionController notifier() =>
      container.read(sessionControllerProvider.notifier);

  group('connect: mapeo del handshake a la fase (m2-handshake.md §3.2)', () {
    test('200, product_id correcto, versión al día -> authRequired', () async {
      await notifier().connect(_serverUrl);
      final SessionState state = container.read(sessionControllerProvider);
      expect(state.phase, ConnectionPhase.authRequired);
      expect(state.server, isNotNull);
      expect(state.server?.serverName, 'Test server');
      expect(state.server?.minimumClientVersion, '0.1.0');
      expect(state.server?.apiVersion, 'v1');
    });

    test(
      'B5 (revisión M2): server_features llega al estado, no se tira',
      () async {
        final ProviderContainer c = _containerWith(
          (_) async => HandshakeResult.success(
            buildHandshakeResponse(
              serverFeatures: const <String>['invitations.preview'],
            ),
          ),
        );
        addTearDown(c.dispose);

        await c.read(sessionControllerProvider.notifier).connect(_serverUrl);

        expect(
          c.read(sessionControllerProvider).server?.serverFeatures,
          <String>['invitations.preview'],
        );
      },
    );

    test('200 pero authentication_required es false -> serverOk', () async {
      final ProviderContainer c = _containerWith(
        (_) async => HandshakeResult.success(
          buildHandshakeResponse(authenticationRequired: false),
        ),
      );
      addTearDown(c.dispose);

      await c.read(sessionControllerProvider.notifier).connect(_serverUrl);

      expect(c.read(sessionControllerProvider).phase, ConnectionPhase.serverOk);
    });

    test('200 pero product_id distinto -> serverError', () async {
      final ProviderContainer c = _containerWith(
        (_) async => HandshakeResult.success(
          buildHandshakeResponse(productId: 'not-melora'),
        ),
      );
      addTearDown(c.dispose);

      await c.read(sessionControllerProvider.notifier).connect(_serverUrl);

      final SessionState state = c.read(sessionControllerProvider);
      expect(state.phase, ConnectionPhase.serverError);
      expect(state.server, isNull);
    });

    test('el cuerpo no es un handshake -> serverError', () async {
      final ProviderContainer c = _containerWith(
        (_) async => const HandshakeResult.failure(
          ApiError(code: kApiErrorCodeInvalidResponse),
        ),
      );
      addTearDown(c.dispose);

      await c.read(sessionControllerProvider.notifier).connect(_serverUrl);

      expect(
        c.read(sessionControllerProvider).phase,
        ConnectionPhase.serverError,
      );
    });

    test(
      '200 pero la versión del cliente está por debajo de la mínima -> incompatible',
      () async {
        final ProviderContainer c = _containerWith(
          (_) async => HandshakeResult.success(
            buildHandshakeResponse(minimumClientVersion: '99.0.0'),
          ),
        );
        addTearDown(c.dispose);

        await c.read(sessionControllerProvider.notifier).connect(_serverUrl);

        final SessionState state = c.read(sessionControllerProvider);
        expect(state.phase, ConnectionPhase.incompatible);
        expect(state.server?.minimumClientVersion, '99.0.0');
      },
    );

    test('200 pero api_version no soportada -> incompatible', () async {
      final ProviderContainer c = _containerWith(
        (_) async =>
            HandshakeResult.success(buildHandshakeResponse(apiVersion: 'v2')),
      );
      addTearDown(c.dispose);

      await c.read(sessionControllerProvider.notifier).connect(_serverUrl);

      expect(
        c.read(sessionControllerProvider).phase,
        ConnectionPhase.incompatible,
      );
    });

    test('426 client.too_old -> incompatible', () async {
      final ProviderContainer c = _containerWith(
        (_) async => const HandshakeResult.failure(
          ApiError(code: 'client.too_old', status: 426),
        ),
      );
      addTearDown(c.dispose);

      await c.read(sessionControllerProvider.notifier).connect(_serverUrl);

      expect(
        c.read(sessionControllerProvider).phase,
        ConnectionPhase.incompatible,
      );
    });

    test(
      'sin conexión, tiempo de espera agotado o 5xx -> serverError',
      () async {
        for (final ApiError error in <ApiError>[
          const ApiError(code: kApiErrorCodeNetwork),
          const ApiError(code: kApiErrorCodeNetwork, status: 500),
          const ApiError(code: kApiErrorCodeNetwork, status: 503),
        ]) {
          final ProviderContainer c = _containerWith(
            (_) async => HandshakeResult.failure(error),
          );
          addTearDown(c.dispose);

          await c.read(sessionControllerProvider.notifier).connect(_serverUrl);

          expect(
            c.read(sessionControllerProvider).phase,
            ConnectionPhase.serverError,
            reason: error.toString(),
          );
        }
      },
    );

    test('B4 (revisión M2): 426 api.version_unsupported -> incompatible, no '
        'serverError', () async {
      // Tabla de m2-handshake.md §3.2: una mayor de API que el cliente no
      // habla es "no compatible", el mismo cubo que `client.too_old`, no
      // un fallo de servidor genérico.
      final ProviderContainer c = _containerWith(
        (_) async => const HandshakeResult.failure(
          ApiError(code: 'api.version_unsupported', status: 426),
        ),
      );
      addTearDown(c.dispose);

      await c.read(sessionControllerProvider.notifier).connect(_serverUrl);

      expect(
        c.read(sessionControllerProvider).phase,
        ConnectionPhase.incompatible,
      );
    });

    test('429 rate_limited -> serverError', () async {
      final ProviderContainer c = _containerWith(
        (_) async => const HandshakeResult.failure(
          ApiError(code: 'rate_limited', status: 429),
        ),
      );
      addTearDown(c.dispose);

      await c.read(sessionControllerProvider.notifier).connect(_serverUrl);

      expect(
        c.read(sessionControllerProvider).phase,
        ConnectionPhase.serverError,
      );
    });

    test('pasa por checking mientras se resuelve el handshake', () async {
      final Completer<HandshakeResult> completer = Completer<HandshakeResult>();
      final ProviderContainer c = _containerWith((_) => completer.future);
      addTearDown(c.dispose);

      final Future<void> pending = c
          .read(sessionControllerProvider.notifier)
          .connect(_serverUrl);

      expect(c.read(sessionControllerProvider).phase, ConnectionPhase.checking);

      completer.complete(HandshakeResult.success(buildHandshakeResponse()));
      await pending;

      expect(
        c.read(sessionControllerProvider).phase,
        ConnectionPhase.authRequired,
      );
    });

    test('B1 (revisión M2), capa 3: una excepción inesperada del repositorio '
        'no deja la fase colgada en checking', () async {
      // Red de seguridad final: aunque las capas de abajo (parseo
      // tolerante, catch de último recurso en `fetchHandshake`) fallaran,
      // `connect` no puede quedarse sin resolver. Antes del arreglo, esto
      // escapaba de `connect` sin capturar y el `await` de abajo relanzaba
      // la excepción en la propia prueba, con la fase congelada en
      // `checking`.
      final ProviderContainer c = _containerWith(
        (_) async => throw StateError('boom'),
      );
      addTearDown(c.dispose);

      await c.read(sessionControllerProvider.notifier).connect(_serverUrl);

      final SessionState state = c.read(sessionControllerProvider);
      expect(state.phase, isNot(ConnectionPhase.checking));
      expect(state.phase, ConnectionPhase.serverError);
    });
  });

  group('detectSecurity (D-48)', () {
    test('HTTPS remoto es válido', () {
      expect(
        notifier().detectSecurity('https://music.melora.io'),
        ConnectionSecurity.httpsRemote,
      );
    });

    test('HTTP en localhost es un aviso, no un rechazo', () {
      expect(
        notifier().detectSecurity('http://localhost:8080'),
        ConnectionSecurity.httpLocalUnencrypted,
      );
    });

    test('HTTP en red privada 192.168.x es un aviso', () {
      expect(
        notifier().detectSecurity('http://192.168.1.5'),
        ConnectionSecurity.httpLocalUnencrypted,
      );
    });

    test('HTTP remoto se rechaza', () {
      expect(
        notifier().detectSecurity('http://example.com'),
        ConnectionSecurity.httpRemoteRejected,
      );
    });

    test('un dominio que empieza por un rango privado NO es privado', () {
      // La comprobación por prefijo de texto dejaba pasar estos: son
      // dominios públicos cualesquiera, no direcciones de red local.
      for (final String url in <String>[
        'http://10.0.0.1.attacker.com',
        'http://192.168.attacker.com',
        'http://172.16.attacker.com',
        'http://127.0.0.1.attacker.com',
        'http://192.168.1.5.example.com',
      ]) {
        expect(
          notifier().detectSecurity(url),
          ConnectionSecurity.httpRemoteRejected,
          reason: url,
        );
      }
    });

    test('las IP privadas literales siguen valiendo', () {
      for (final String url in <String>[
        'http://10.1.2.3',
        'http://172.20.0.9:8080',
        'http://127.0.0.1:3000',
        'http://melora.local',
      ]) {
        expect(
          notifier().detectSecurity(url),
          ConnectionSecurity.httpLocalUnencrypted,
          reason: url,
        );
      }
    });

    test('sin esquema se asume https, nunca http', () async {
      expect(
        notifier().detectSecurity('melora.example.com'),
        ConnectionSecurity.httpsRemote,
      );

      await notifier().connect('melora.example.com');
      expect(
        container.read(sessionControllerProvider).server?.url,
        'https://melora.example.com',
      );
    });

    test(
      'connect con HTTP remoto no conecta: fase queda disconnected',
      () async {
        await notifier().connect('http://example.com');
        final SessionState state = container.read(sessionControllerProvider);
        expect(state.phase, ConnectionPhase.disconnected);
        expect(state.security, ConnectionSecurity.httpRemoteRejected);
        expect(state.errorMessage, isNotNull);
      },
    );
  });

  group(
    'signIn: mapeo de resultados (docs/specifications/m3-login.md §6.2)',
    () {
      test('LoginSuccess: autentica, carga las sesiones activas y guarda el '
          'token en el estado', () async {
        // `rememberDevice` refleja lo guardado (M29 P7b): hace falta un
        // almacén que guarde, no el real, que en pruebas no existe.
        container = _containerWith(
          _authRequiredHandler,
          tokenStore: FakeTokenStore(),
        );
        addTearDown(container.dispose);
        await notifier().connect(_serverUrl);
        await notifier().signIn(
          username: _username,
          password: _password,
          rememberDevice: true,
        );

        final SessionState state = container.read(sessionControllerProvider);
        expect(state.phase, ConnectionPhase.authenticated);
        expect(state.user?.username, 'joel');
        expect(state.permissions, joel.permissions);
        expect(state.rememberDevice, isTrue);
        expect(state.errorMessage, isNull);
        expect(state.activeSessions.length, _threeSessions().length);
        // El token queda en memoria, dentro del propio estado (§6.3): esta
        // es la única prueba que puede afirmar eso sin un servidor real.
        expect(state.tokens, isNotNull);
        expect(state.tokens?.accessToken, 'test-access-token');
        expect(state.tokens?.sessionId, 'session-test');
        expect(state.tokens?.expiresIn, const Duration(seconds: 900));
      });

      test('LoginInvalidCredentials (401 auth.invalid_credentials): deja '
          'errorMessage, no autentica y no guarda ningún token', () async {
        final ProviderContainer c = _containerWith(
          _authRequiredHandler,
          loginHandler: alwaysReturning(const LoginInvalidCredentials()),
        );
        addTearDown(c.dispose);
        final SessionController controller = c.read(
          sessionControllerProvider.notifier,
        );
        await controller.connect(_serverUrl);
        final ConnectionPhase phaseBefore = c
            .read(sessionControllerProvider)
            .phase;

        await controller.signIn(
          username: _username,
          password: 'wrong-password',
          rememberDevice: false,
        );

        final SessionState state = c.read(sessionControllerProvider);
        expect(state.phase, phaseBefore);
        expect(state.errorMessage, AppStrings.loginInvalidCredentials);
        expect(state.user, isNull);
        expect(state.tokens, isNull);
      });

      test('LoginRateLimited (429 rate_limited): deja el mensaje con el '
          'Retry-After y no cambia de fase', () async {
        final ProviderContainer c = _containerWith(
          _authRequiredHandler,
          loginHandler: alwaysReturning(
            const LoginRateLimited(Duration(seconds: 5)),
          ),
        );
        addTearDown(c.dispose);
        final SessionController controller = c.read(
          sessionControllerProvider.notifier,
        );
        await controller.connect(_serverUrl);

        await controller.signIn(
          username: _username,
          password: _password,
          rememberDevice: false,
        );

        final SessionState state = c.read(sessionControllerProvider);
        expect(state.phase, ConnectionPhase.authRequired);
        expect(state.errorMessage, AppStrings.loginRateLimitedMessage(5));
        expect(state.tokens, isNull);
      });

      test('LoginUnreachable: sigue en authRequired, no salta a serverError '
          '(decisión de §6.2, a diferencia del handshake de M2)', () async {
        final ProviderContainer c = _containerWith(
          _authRequiredHandler,
          loginHandler: alwaysReturning(const LoginUnreachable()),
        );
        addTearDown(c.dispose);
        final SessionController controller = c.read(
          sessionControllerProvider.notifier,
        );
        await controller.connect(_serverUrl);

        await controller.signIn(
          username: _username,
          password: _password,
          rememberDevice: false,
        );

        final SessionState state = c.read(sessionControllerProvider);
        expect(state.phase, ConnectionPhase.authRequired);
        expect(state.errorMessage, AppStrings.loginServerUnreachable);
      });

      test('LoginServerError (5xx, o 200 que no encaja con el contrato): igual '
          'que LoginUnreachable, sigue en authRequired', () async {
        final ProviderContainer c = _containerWith(
          _authRequiredHandler,
          loginHandler: alwaysReturning(const LoginServerError()),
        );
        addTearDown(c.dispose);
        final SessionController controller = c.read(
          sessionControllerProvider.notifier,
        );
        await controller.connect(_serverUrl);

        await controller.signIn(
          username: _username,
          password: _password,
          rememberDevice: false,
        );

        final SessionState state = c.read(sessionControllerProvider);
        expect(state.phase, ConnectionPhase.authRequired);
        expect(state.errorMessage, AppStrings.loginServerUnreachable);
      });

      test(
        'LoginClientTooOld (426 client.too_old): pasa a incompatible',
        () async {
          final ProviderContainer c = _containerWith(
            _authRequiredHandler,
            loginHandler: alwaysReturning(const LoginClientTooOld('2.0.0')),
          );
          addTearDown(c.dispose);
          final SessionController controller = c.read(
            sessionControllerProvider.notifier,
          );
          await controller.connect(_serverUrl);

          await controller.signIn(
            username: _username,
            password: _password,
            rememberDevice: false,
          );

          expect(
            c.read(sessionControllerProvider).phase,
            ConnectionPhase.incompatible,
          );
        },
      );
    },
  );

  group('B1 (revisión M3): sin servidor conectado, signIn falla cerrado', () {
    test('no llama al repositorio y el estado refleja el error, no el host de '
        'demostración de M0', () async {
      // Antes de la corrección, `signIn` caía a
      // `mock_users.currentServerInfo.url`
      // (`https://music.melora.io`, un dominio que este proyecto no
      // controla) cuando no había `server` en el estado, y llamaba al
      // repositorio con las credenciales igualmente.
      bool repositoryCalled = false;
      final ProviderContainer c = ProviderContainer(
        overrides: [
          authRepositoryProvider.overrideWithValue(
            FakeAuthRepository(({
              required String baseUrl,
              required String username,
              required String password,
              required bool rememberDevice,
              String? deviceName,
              String? platform,
              String? deviceId,
            }) async {
              repositoryCalled = true;
              return LoginSuccess(buildLoginResponse());
            }),
          ),
        ],
      );
      addTearDown(c.dispose);

      await c
          .read(sessionControllerProvider.notifier)
          .signIn(
            username: _username,
            password: _password,
            rememberDevice: false,
          );

      expect(
        repositoryCalled,
        isFalse,
        reason: 'sin servidor conectado no se debe llamar a nadie',
      );
      final SessionState state = c.read(sessionControllerProvider);
      expect(state.phase, ConnectionPhase.disconnected);
      expect(state.user, isNull);
      expect(state.tokens, isNull);
      expect(state.errorMessage, isNotNull);
    });
  });

  group(
    'B2 (revisión M3): copyWith(errorMessage: null) no puede ser un no-op',
    () {
      test('connect limpia el errorMessage de un login anterior al entrar en '
          'checking, no solo cuando termina', () async {
        int handshakeCalls = 0;
        final Completer<HandshakeResult> secondHandshake =
            Completer<HandshakeResult>();
        Future<HandshakeResult> handler(String url) async {
          handshakeCalls++;
          if (handshakeCalls == 1) {
            return HandshakeResult.success(buildHandshakeResponse());
          }
          return secondHandshake.future;
        }

        final ProviderContainer c = _containerWith(
          handler,
          loginHandler: alwaysReturning(const LoginInvalidCredentials()),
        );
        addTearDown(c.dispose);
        final SessionController controller = c.read(
          sessionControllerProvider.notifier,
        );

        await controller.connect(_serverUrl);
        await controller.signIn(
          username: _username,
          password: 'wrong-password',
          rememberDevice: false,
        );
        expect(
          c.read(sessionControllerProvider).errorMessage,
          AppStrings.loginInvalidCredentials,
        );

        // Un segundo `connect` (por ejemplo, tras "Change server") no debe
        // arrastrar ese mensaje mientras resuelve el nuevo handshake: la
        // prueba lo comprueba en `checking`, antes de que la reconstrucción
        // final del estado lo borre de todas formas.
        final Future<void> pending = controller.connect(_serverUrl);
        expect(
          c.read(sessionControllerProvider).phase,
          ConnectionPhase.checking,
        );
        expect(c.read(sessionControllerProvider).errorMessage, isNull);

        secondHandshake.complete(
          HandshakeResult.success(buildHandshakeResponse()),
        );
        await pending;
      });

      test('LoginClientTooOld limpia el errorMessage de credenciales de un '
          'intento anterior', () async {
        LoginResult nextResult = const LoginInvalidCredentials();
        final ProviderContainer c = _containerWith(
          _authRequiredHandler,
          loginHandler:
              ({
                required String baseUrl,
                required String username,
                required String password,
                required bool rememberDevice,
                String? deviceName,
                String? platform,
                String? deviceId,
              }) async => nextResult,
        );
        addTearDown(c.dispose);
        final SessionController controller = c.read(
          sessionControllerProvider.notifier,
        );
        await controller.connect(_serverUrl);
        await controller.signIn(
          username: _username,
          password: 'wrong-password',
          rememberDevice: false,
        );
        expect(
          c.read(sessionControllerProvider).errorMessage,
          AppStrings.loginInvalidCredentials,
        );

        nextResult = const LoginClientTooOld('2.0.0');
        await controller.signIn(
          username: _username,
          password: _password,
          rememberDevice: false,
        );

        final SessionState state = c.read(sessionControllerProvider);
        expect(state.phase, ConnectionPhase.incompatible);
        expect(state.errorMessage, isNull);
      });
    },
  );

  group('signIn: el nombre de dispositivo sale en el idioma activo', () {
    // Plataforma real del anfitrión de la prueba -> nombre en inglés y en
    // español; el controlador la lee de `LayoutResolver.platformName()`.
    const Map<String, List<String>> namesByPlatform = {
      'android': ['Android device', 'Dispositivo Android'],
      'windows': ['Windows PC', 'PC con Windows'],
      'linux': ['Linux PC', 'PC con Linux'],
      'macos': ['Mac', 'Mac'],
    };

    tearDown(() {
      AppCatalog.activate(AppLocale.english);
      AppCatalog.replaceSpanish(spanishTable);
    });

    Future<({String? deviceName, String? platform})> signInAndCapture() async {
      String? sentName;
      String? sentPlatform;
      final ProviderContainer c = _containerWith(
        _authRequiredHandler,
        loginHandler:
            ({
              required String baseUrl,
              required String username,
              required String password,
              required bool rememberDevice,
              String? deviceName,
              String? platform,
              String? deviceId,
            }) async {
              sentName = deviceName;
              sentPlatform = platform;
              return LoginSuccess(buildLoginResponse());
            },
      );
      addTearDown(c.dispose);
      final SessionController controller = c.read(
        sessionControllerProvider.notifier,
      );
      await controller.connect(_serverUrl);
      await controller.signIn(
        username: _username,
        password: _password,
        rememberDevice: false,
      );
      return (deviceName: sentName, platform: sentPlatform);
    }

    test('en inglés manda el literal de siempre', () async {
      AppCatalog.activate(AppLocale.english);
      final sent = await signInAndCapture();
      expect(sent.deviceName, namesByPlatform[sent.platform]![0]);
    });

    test('en español manda el nombre traducido', () async {
      AppCatalog.replaceSpanish(spanishTable);
      AppCatalog.activate(AppLocale.spanish);
      final sent = await signInAndCapture();
      expect(sent.deviceName, namesByPlatform[sent.platform]![1]);
    });
  });

  group('signIn: la contraseña nunca queda expuesta', () {
    test('ni AuthTokens.toString ni SessionState.toString mencionan la '
        'contraseña ni el access token', () async {
      const String secretPassword = 'a-very-secret-password';
      await notifier().connect(_serverUrl);
      await notifier().signIn(
        username: _username,
        password: secretPassword,
        rememberDevice: true,
      );

      final SessionState state = container.read(sessionControllerProvider);
      expect(state.toString(), isNot(contains(secretPassword)));
      expect(state.toString(), isNot(contains('test-access-token')));
      expect(state.tokens.toString(), isNot(contains('test-access-token')));
      expect(state.tokens.toString(), isNot(contains(secretPassword)));
    });
  });

  group('signOut', () {
    test('vacía la caché de carátulas (D-249)', () async {
      int clears = 0;
      final ProviderContainer c = _containerWith(
        _authRequiredHandler,
        artworkCacheClearer: () async {
          clears++;
        },
      );
      addTearDown(c.dispose);
      await c.read(sessionControllerProvider.notifier).connect(_serverUrl);
      await c
          .read(sessionControllerProvider.notifier)
          .signIn(
            username: _username,
            password: _password,
            rememberDevice: true,
          );

      await c.read(sessionControllerProvider.notifier).signOut();

      // Dos: el borrado del cierre y el barrido final (CF12).
      expect(clears, 2);
    });

    test('si vaciar la caché falla, la sesión se cierra igual', () async {
      final ProviderContainer c = _containerWith(
        _authRequiredHandler,
        artworkCacheClearer: () async => throw StateError('disco'),
      );
      addTearDown(c.dispose);
      await c.read(sessionControllerProvider.notifier).connect(_serverUrl);
      await c
          .read(sessionControllerProvider.notifier)
          .signIn(
            username: _username,
            password: _password,
            rememberDevice: true,
          );

      await c.read(sessionControllerProvider.notifier).signOut();

      expect(
        c.read(sessionControllerProvider).phase,
        ConnectionPhase.authRequired,
      );
    });

    test('vuelve a authRequired y limpia usuario y permisos', () async {
      await notifier().connect(_serverUrl);
      await notifier().signIn(
        username: _username,
        password: _password,
        rememberDevice: true,
      );

      await notifier().signOut();

      final SessionState state = container.read(sessionControllerProvider);
      expect(state.phase, ConnectionPhase.authRequired);
      expect(state.user, isNull);
      expect(state.permissions, isEmpty);
      expect(state.activeSessions, isEmpty);
    });

    test(
      'llama a POST /auth/logout con la sesión ya autenticada '
      '(docs/specifications/m4-sessions.md §7.3)',
      () async {
        int logoutCalls = 0;
        final ProviderContainer c = _containerWith(
          _authRequiredHandler,
          logoutHandler: ({required String baseUrl}) async {
            logoutCalls++;
          },
        );
        addTearDown(c.dispose);
        await c.read(sessionControllerProvider.notifier).connect(_serverUrl);
        await c
            .read(sessionControllerProvider.notifier)
            .signIn(username: _username, password: _password, rememberDevice: true);

        await c.read(sessionControllerProvider.notifier).signOut();

        expect(logoutCalls, 1);
        expect(
          c.read(sessionControllerProvider).phase,
          ConnectionPhase.authRequired,
        );
      },
    );

    test(
      'un fallo del logout en el servidor no impide cerrar sesión en el '
      'cliente (§7.3: el objetivo es del cliente, no del servidor)',
      () async {
        final ProviderContainer c = _containerWith(
          _authRequiredHandler,
          logoutHandler: ({required String baseUrl}) async {
            throw StateError('503 unavailable');
          },
        );
        addTearDown(c.dispose);
        await c.read(sessionControllerProvider.notifier).connect(_serverUrl);
        await c
            .read(sessionControllerProvider.notifier)
            .signIn(username: _username, password: _password, rememberDevice: true);

        await c.read(sessionControllerProvider.notifier).signOut();

        expect(
          c.read(sessionControllerProvider).phase,
          ConnectionPhase.authRequired,
        );
      },
    );
  });

  group(
    'onSessionEnded (R-C5): reacción a la muerte de sesión detectada por '
    'SessionInterceptor',
    () {
      test(
        'borra el refresh token del almacén y vuelve a authRequired con '
        'tokens en null, igual que signOut',
        () async {
          final FakeTokenStore tokenStore = FakeTokenStore(
            initialRefreshToken: 'a-refresh-token',
          );
          final ProviderContainer c = _containerWith(
            _authRequiredHandler,
            tokenStore: tokenStore,
          );
          addTearDown(c.dispose);
          final SessionController controller = c.read(
            sessionControllerProvider.notifier,
          );

          await controller.connect(_serverUrl);
          await controller.signIn(
            username: _username,
            password: _password,
            rememberDevice: true,
          );
          expect(
            c.read(sessionControllerProvider).phase,
            ConnectionPhase.authenticated,
          );

          await controller.onSessionEnded();

          final SessionState state = c.read(sessionControllerProvider);
          expect(state.phase, ConnectionPhase.authRequired);
          expect(state.tokens, isNull);
          expect(state.user, isNull);
          expect(tokenStore.hasRefreshToken, isFalse);
          expect(tokenStore.clearCalls, 2);
          // P3/§8.5 (decisión del owner, 2026-09-25): vuelve al login con
          // una explicación en el hueco de mensaje que ya existe bajo los
          // campos -- no una pantalla nueva.
          expect(state.errorMessage, AppStrings.loginSessionEnded);
        },
      );

      test(
        'sin sesión viva no hace nada: no borra el almacén ni cambia de fase',
        () async {
          // Contrato nuevo tras la revisión de M4. Antes esto reseteaba el
          // estado y vaciaba el almacén aunque no hubiera sesión que
          // terminar, y ese camino resultó ser destructivo de verdad: una
          // petición que salía sin credencial por un error de orden del
          // propio cliente recibía `401 auth.token_missing`, y el
          // interceptor borraba el refresh token recién guardado. Ahora es
          // un no-op, lo que además lo hace idempotente frente a varias
          // peticiones en cola que caen juntas.
          final FakeTokenStore tokenStore = FakeTokenStore(
            initialRefreshToken: 'no-debe-desaparecer',
          );
          final ProviderContainer c = _containerWith(
            _authRequiredHandler,
            tokenStore: tokenStore,
          );
          addTearDown(c.dispose);

          await c.read(sessionControllerProvider.notifier).onSessionEnded();

          expect(tokenStore.hasRefreshToken, isTrue);
          expect(tokenStore.clearCalls, 0);
        },
      );
    },
  );

  group('gestión de sesiones activas (D-28)', () {
    Future<void> signIn() async {
      await notifier().connect(_serverUrl);
      await notifier().signIn(
        username: _username,
        password: _password,
        rememberDevice: true,
      );
    }

    test(
      'revocar una sesión no actual la quita y mantiene la sesión',
      () async {
        await signIn();
        final String otherSessionId = _threeSessions()
            .firstWhere((SessionListItemResponse item) => !item.isCurrent)
            .id;

        await notifier().revokeSession(otherSessionId);

        final SessionState state = container.read(sessionControllerProvider);
        expect(state.phase, ConnectionPhase.authenticated);
        expect(
          state.activeSessions.any(
            (Session session) => session.id == otherSessionId,
          ),
          isFalse,
        );
        expect(state.activeSessions.length, _threeSessions().length - 1);
      },
    );

    test(
      'revocar una sesión no actual llama a DELETE /me/sessions/{id}',
      () async {
        String? revokedId;
        final ProviderContainer c = _containerWith(
          _authRequiredHandler,
          revokeSessionHandler: ({
            required String baseUrl,
            required String sessionId,
          }) async {
            revokedId = sessionId;
            return const RevokeSessionSuccess();
          },
        );
        addTearDown(c.dispose);
        await c.read(sessionControllerProvider.notifier).connect(_serverUrl);
        await c
            .read(sessionControllerProvider.notifier)
            .signIn(username: _username, password: _password, rememberDevice: true);

        await c
            .read(sessionControllerProvider.notifier)
            .revokeSession('session-windows-pc');

        expect(revokedId, 'session-windows-pc');
      },
    );

    test('revocar la sesión actual equivale a cerrar sesión', () async {
      await signIn();
      final String currentSessionId = _threeSessions()
          .firstWhere((SessionListItemResponse item) => item.isCurrent)
          .id;

      await notifier().revokeSession(currentSessionId);

      expect(
        container.read(sessionControllerProvider).phase,
        ConnectionPhase.authRequired,
      );
    });

    test(
      'un 200 tardío de revocar la sesión actual no cierra la de otro usuario',
      () async {
        final Completer<RevokeSessionResult> held =
            Completer<RevokeSessionResult>();
        String loggedInAs = 'user-a';
        final FakeTokenStore tokenStore = FakeTokenStore();
        final ProviderContainer c = _containerWith(
          _authRequiredHandler,
          tokenStore: tokenStore,
          loginHandler: ({
            required String baseUrl,
            required String username,
            required String password,
            required bool rememberDevice,
            String? deviceName,
            String? platform,
            String? deviceId,
          }) async => LoginSuccess(
            buildLoginResponse(
              userId: loggedInAs,
              username: loggedInAs,
              refreshToken: 'refresh-$loggedInAs',
            ),
          ),
          bootstrapHandler: ({required String baseUrl}) async =>
              BootstrapSuccess(
                buildBootstrapResponse(
                  userId: loggedInAs,
                  username: loggedInAs,
                ),
              ),
          revokeSessionHandler: ({
            required String baseUrl,
            required String sessionId,
          }) => held.future,
        );
        addTearDown(c.dispose);
        final SessionController controller = c.read(
          sessionControllerProvider.notifier,
        );
        await controller.connect(_serverUrl);
        await controller.signIn(
          username: 'a',
          password: _password,
          rememberDevice: true,
        );
        final String currentId = _threeSessions()
            .firstWhere((SessionListItemResponse item) => item.isCurrent)
            .id;

        final Future<bool> pending = controller.revokeSession(currentId);
        await controller.signOut();
        loggedInAs = 'user-b';
        await controller.signIn(
          username: 'b',
          password: _password,
          rememberDevice: true,
        );
        held.complete(const RevokeSessionSuccess());
        final bool result = await pending;

        final SessionState state = c.read(sessionControllerProvider);
        expect(result, isFalse);
        expect(state.phase, ConnectionPhase.authenticated);
        expect(state.user?.id, 'user-b');
        expect(await tokenStore.readRefreshToken(), 'refresh-user-b');
      },
    );

    test('revocar todas las demás deja solo la actual', () async {
      await signIn();
      await notifier().revokeAllOtherSessions();

      final SessionState state = container.read(sessionControllerProvider);
      expect(state.phase, ConnectionPhase.authenticated);
      expect(state.activeSessions.length, 1);
      expect(state.activeSessions.single.isCurrent, isTrue);
    });

    test('revocar todas las sesiones cierra también la propia', () async {
      await signIn();
      await notifier().revokeAllSessions();

      final SessionState state = container.read(sessionControllerProvider);
      expect(state.phase, ConnectionPhase.authRequired);
      expect(state.activeSessions, isEmpty);
    });

    test(
      'revocar todas las sesiones llama a POST /me/sessions/revoke con '
      'scope: all',
      () async {
        SessionRevokeScope? calledScope;
        final ProviderContainer c = _containerWith(
          _authRequiredHandler,
          revokeSessionsHandler: ({
            required String baseUrl,
            required SessionRevokeScope scope,
          }) async {
            calledScope = scope;
            return const RevokeSessionsSuccess(3);
          },
        );
        addTearDown(c.dispose);
        await c.read(sessionControllerProvider.notifier).connect(_serverUrl);
        await c
            .read(sessionControllerProvider.notifier)
            .signIn(username: _username, password: _password, rememberDevice: true);

        await c.read(sessionControllerProvider.notifier).revokeAllSessions();

        expect(calledScope, SessionRevokeScope.all);
        expect(
          c.read(sessionControllerProvider).phase,
          ConnectionPhase.authRequired,
        );
      },
    );
  });


  group('D-249 / R-H3: toda salida de sesión vacía la caché de carátulas', () {
    const ServerArtwork pendingArtwork = ServerArtwork(
      artworkId: 'art-previous-user',
      state: ServerArtworkState.pending,
    );

    // Cada camino que termina la sesión, con el mismo contrato.
    final Map<String, Future<void> Function(ProviderContainer)> endings =
        <String, Future<void> Function(ProviderContainer)>{
      'revocar la sesión actual': (ProviderContainer c) async {
        final String currentId = _threeSessions()
            .firstWhere((SessionListItemResponse item) => item.isCurrent)
            .id;
        await c
            .read(sessionControllerProvider.notifier)
            .revokeSession(currentId);
      },
      'cerrar sesión en todas partes': (ProviderContainer c) =>
          c.read(sessionControllerProvider.notifier).revokeAllSessions(),
      'muerte de sesión por 401 o fallo de refresh': (ProviderContainer c) =>
          c.read(sessionControllerProvider.notifier).onSessionEnded(),
    };

    for (final MapEntry<String, Future<void> Function(ProviderContainer)> ending
        in endings.entries) {
      Future<ProviderContainer> signedIn(
        Future<void> Function() clearer,
      ) async {
        final ProviderContainer c = _containerWith(
          _authRequiredHandler,
          artworkCacheClearer: clearer,
        );
        addTearDown(c.dispose);
        await c.read(sessionControllerProvider.notifier).connect(_serverUrl);
        await c
            .read(sessionControllerProvider.notifier)
            .signIn(
              username: _username,
              password: _password,
              rememberDevice: true,
            );
        c.read(artworkStoreProvider.notifier).merge(pendingArtwork);
        expect(c.read(artworkStoreProvider), isNotEmpty);
        return c;
      }

      test('${ending.key}: vacía la caché (y la barre al final) y reinicia el almacén', () async {
        int clears = 0;
        final ProviderContainer c = await signedIn(() async {
          clears++;
        });

        await ending.value(c);

        expect(clears, 2);
        expect(c.read(artworkStoreProvider), isEmpty);
        expect(
          c.read(sessionControllerProvider).phase,
          ConnectionPhase.authRequired,
        );
      });

      test('${ending.key}: si vaciar la caché falla, sale igual', () async {
        final ProviderContainer c = await signedIn(
          () async => throw StateError('disco'),
        );

        await ending.value(c);

        expect(
          c.read(sessionControllerProvider).phase,
          ConnectionPhase.authRequired,
        );
        expect(c.read(artworkStoreProvider), isEmpty);
      });
    }
  });

  group('CF6 (RA-1, H-2, H-3): lo que se reconstruye al cerrar sesión', () {
    const String idA = '11111111-2222-3333-4444-555555555555';
    const String idB = '66666666-7777-8888-9999-000000000000';
    late Directory cacheDirectory;
    late _ArtworkAdapter bytesAdapter;
    late _ArtworkAdapter ticketsAdapter;

    setUp(() {
      cacheDirectory = Directory.systemTemp.createTempSync('melora_cf6_');
      addTearDown(() {
        if (cacheDirectory.existsSync()) {
          cacheDirectory.deleteSync(recursive: true);
        }
      });
      bytesAdapter = _ArtworkAdapter(
        (RequestOptions _) => ResponseBody.fromBytes(
          <int>[1, 2, 3],
          200,
          headers: <String, List<String>>{},
        ),
      );
      ticketsAdapter = _ArtworkAdapter(
        (RequestOptions _) => ResponseBody.fromString(
          jsonEncode(<String, dynamic>{
            'artworks': <Map<String, dynamic>>[
              <String, dynamic>{
                'artwork_id': idB,
                'state': 'available',
                'blurhash': null,
                'url': '/api/v1/media/artwork/$idB/{profile}?ticket=new',
                'expires_at': '2030-01-01T00:00:00Z',
              },
            ],
          }),
          200,
          headers: <String, List<String>>{
            Headers.contentTypeHeader: <String>[Headers.jsonContentType],
          },
        ),
      );
    });

    Future<void> signIn(ProviderContainer c) => c
        .read(sessionControllerProvider.notifier)
        .signIn(username: _username, password: _password, rememberDevice: true);

    Future<ProviderContainer> signedIn({
      Future<void> Function()? artworkCacheClearer,
      TokenStore? tokenStore,
      RefreshHandler? refreshHandler,
      List<Override> extraOverrides = const <Override>[],
      bool cacheDependsOnSession = false,
    }) async {
      final ProviderContainer c = _containerWith(
        _authRequiredHandler,
        artworkCacheClearer: artworkCacheClearer,
        tokenStore: tokenStore,
        refreshHandler: refreshHandler,
        extraOverrides: <Override>[
          ...extraOverrides,
          // Con `cacheDependsOnSession` la cadena real queda intacta: la caché
          // observa `artworkProfilesProvider`, que observa la sesión.
          if (!cacheDependsOnSession)
            artworkProfilesProvider.overrideWithValue(const <ArtworkProfile>[
              ArtworkProfile(name: 'p1', maxPx: 192),
            ]),
          artworkDiskCacheProvider.overrideWith((Ref ref) {
            if (cacheDependsOnSession) ref.watch(artworkProfilesProvider);
            return ArtworkDiskCache(
              directory: cacheDirectory,
              profiles: <String>{'p1'},
            );
          }),
          artworkBytesClientProvider.overrideWithValue(
            ArtworkBytesClient(Dio()..httpClientAdapter = bytesAdapter),
          ),
          sessionDioProvider.overrideWithValue(
            Dio(BaseOptions(validateStatus: (int? s) => s != null && s < 300))
              ..httpClientAdapter = ticketsAdapter,
          ),
        ],
      );
      addTearDown(c.dispose);
      await c.read(sessionControllerProvider.notifier).connect(_serverUrl);
      await signIn(c);
      await c.read(artworkDiskCacheProvider.future);
      return c;
    }

    test(
      'cerrar y volver a entrar: la portada carga y la renovación fusiona en '
      'el almacén nuevo, sin excepción',
      () async {
        final ProviderContainer c = await signedIn();
        c
            .read(artworkStoreProvider.notifier)
            .merge(_artworkWithTicket(idA, expiresAt: DateTime.utc(2030)));
        expect(c.read(artworkLoaderProvider), isNotNull);

        await c.read(sessionControllerProvider.notifier).onSessionEnded();
        await signIn(c);

        c
            .read(artworkStoreProvider.notifier)
            .merge(_artworkWithTicket(idB, expiresAt: DateTime.utc(2030)));
        final ArtworkLoader? loader = c.read(artworkLoaderProvider);
        expect(loader, isNotNull);
        final ArtworkLoadResult loaded = await loader!.load(idB, 'p1');
        expect(loaded, isA<ArtworkBytes>());
        expect(bytesAdapter.requested.single, contains(idB));

        final ArtworkRenewalResult renewed = await c
            .read(artworkTicketsRepositoryProvider)
            .renew(baseUrl: _serverUrl, artworkIds: <String>[idB]);
        expect(renewed, isA<ArtworkRenewalSuccess>());
        expect(
          c.read(artworkStoreProvider.notifier).lookup(idB)!.urlTemplate,
          contains('ticket=new'),
        );
      },
    );

    test('CF16: lo que A fusiona tras bajar la bandera de cierre no llega al '
        'almacén de B', () async {
      final ProviderContainer c = await signedIn();
      await c.read(sessionControllerProvider.notifier).onSessionEnded();
      // Respuesta tardía de A: la bandera de cierre ya bajó.
      c
          .read(artworkStoreProvider.notifier)
          .merge(_artworkWithTicket(idA, expiresAt: DateTime.utc(2030)));
      expect(c.read(artworkStoreProvider), isNotEmpty);

      await signIn(c);

      expect(c.read(artworkStoreProvider), isEmpty);
      c
          .read(artworkStoreProvider.notifier)
          .merge(_artworkWithTicket(idB, expiresAt: DateTime.utc(2030)));
      expect(c.read(artworkStoreProvider.notifier).lookup(idB), isNotNull);
      expect(c.read(artworkStoreProvider.notifier).lookup(idA), isNull);
    });

    test('H-2: el lote del renovador en cola no sale tras el cierre', () async {
      final ProviderContainer c = await signedIn();
      c
          .read(artworkTicketRenewerProvider)
          .requestIfExpiring(
            _artworkWithTicket(idB, expiresAt: DateTime.utc(2020)),
          );

      await c.read(sessionControllerProvider.notifier).onSessionEnded();
      await Future<void>.delayed(
        kArtworkRenewalDebounce + const Duration(milliseconds: 200),
      );

      expect(ticketsAdapter.requested, isEmpty);
    });

    test('CF11 (RA3-2): una renovación en vuelo al cerrar no fusiona su '
        'respuesta en el almacén del siguiente', () async {
      final Completer<void> release = Completer<void>();
      ticketsAdapter = _ArtworkAdapter((RequestOptions _) async {
        await release.future;
        return ResponseBody.fromString(
          jsonEncode(<String, dynamic>{
            'artworks': <Map<String, dynamic>>[
              <String, dynamic>{
                'artwork_id': idA,
                'state': 'available',
                'blurhash': null,
                'url': '/api/v1/media/artwork/$idA/{profile}?ticket=of-a',
                'expires_at': '2030-01-01T00:00:00Z',
              },
            ],
          }),
          200,
          headers: <String, List<String>>{
            Headers.contentTypeHeader: <String>[Headers.jsonContentType],
          },
        );
      });
      final ProviderContainer c = await signedIn();
      final Future<ArtworkRenewalResult> inFlight = c
          .read(artworkTicketsRepositoryProvider)
          .renew(baseUrl: _serverUrl, artworkIds: <String>[idA]);
      await Future<void>.delayed(const Duration(milliseconds: 50));

      await c.read(sessionControllerProvider.notifier).onSessionEnded();
      await signIn(c);
      release.complete();
      await inFlight;

      expect(c.read(artworkStoreProvider.notifier).lookup(idA), isNull);
      expect(c.read(artworkStoreProvider), isEmpty);
    });

    test('D-249: cerrar sesión vacía la caché de imágenes de Flutter', () async {
      final ProviderContainer c = await signedIn();
      PaintingBinding.instance.imageCache.maximumSize = 10;
      final Object key = Object();
      PaintingBinding.instance.imageCache.putIfAbsent(
        key,
        () => OneFrameImageStreamCompleter(
          Completer<ImageInfo>().future,
        ),
      );
      expect(PaintingBinding.instance.imageCache.pendingImageCount, 1);

      await c.read(sessionControllerProvider.notifier).onSessionEnded();

      expect(PaintingBinding.instance.imageCache.pendingImageCount, 0);
      expect(PaintingBinding.instance.imageCache.containsKey(key), isFalse);
    });

    test('H-3: una descarga en vuelo al cerrar no recrea ficheros', () async {
      final Completer<void> release = Completer<void>();
      bytesAdapter = _ArtworkAdapter((RequestOptions _) async {
        await release.future;
        return ResponseBody.fromBytes(
          <int>[1, 2, 3],
          200,
          headers: <String, List<String>>{},
        );
      });
      final ProviderContainer c = await signedIn();
      c
          .read(artworkStoreProvider.notifier)
          .merge(_artworkWithTicket(idA, expiresAt: DateTime.utc(2030)));
      final Object? loaderBefore = c.read(artworkLoaderProvider);
      final Future<ArtworkLoadResult> inFlight = c
          .read(artworkLoaderProvider)!
          .load(idA, 'p1');
      await Future<void>.delayed(const Duration(milliseconds: 50));

      await c.read(sessionControllerProvider.notifier).onSessionEnded();
      release.complete();
      await inFlight;

      final bool hasFiles =
          cacheDirectory.existsSync() &&
          cacheDirectory.listSync(recursive: true).whereType<File>().isNotEmpty;
      expect(c.read(artworkLoaderProvider), isNot(same(loaderBefore)));
      expect(hasFiles, isFalse);
    });

    test('CF10 (RA3-1): una descarga que acaba durante el borrado del '
        'disco no recrea el directorio', () async {
      final Completer<void> release = Completer<void>();
      bytesAdapter = _ArtworkAdapter((RequestOptions _) async {
        await release.future;
        return ResponseBody.fromBytes(
          <int>[1, 2, 3],
          200,
          headers: <String, List<String>>{},
        );
      });
      Future<ArtworkLoadResult>? inFlight;
      final ProviderContainer c = await signedIn(
        artworkCacheClearer: () async {
          // La descarga se resuelve mientras el cierre aún espera al disco.
          if (!release.isCompleted) release.complete();
          await inFlight;
        },
      );
      c
          .read(artworkStoreProvider.notifier)
          .merge(_artworkWithTicket(idA, expiresAt: DateTime.utc(2030)));
      inFlight = c.read(artworkLoaderProvider)!.load(idA, 'p1');
      await Future<void>.delayed(const Duration(milliseconds: 50));

      await c.read(sessionControllerProvider.notifier).onSessionEnded();
      await inFlight;

      expect(_artworkFilesIn(cacheDirectory), isEmpty);
    });

    test('CF12 (RA4-1): un cargador reconstruido mientras el cierre espera '
        'a tokenStore.clear() no descarga ni escribe', () async {
      final _HeldClearTokenStore tokenStore = _HeldClearTokenStore();
      final ProviderContainer c = await signedIn(tokenStore: tokenStore);
      tokenStore.hold();
      c
          .read(artworkStoreProvider.notifier)
          .merge(_artworkWithTicket(idA, expiresAt: DateTime.utc(2030)));
      final ArtworkLoader? loaderBefore = c.read(artworkLoaderProvider);
      expect(loaderBefore, isNotNull);

      final Future<void> ending = c
          .read(sessionControllerProvider.notifier)
          .onSessionEnded();
      await Future<void>.delayed(const Duration(milliseconds: 50));
      // El cierre sigue esperando a tokenStore.clear(): la sesión aún no ha
      // pasado a authRequired. Una portada montada que reintenta lee el
      // cargador, que Riverpod ha reconstruido.
      final ArtworkLoader? loaderDuring = c.read(artworkLoaderProvider);
      expect(loaderDuring, isNot(same(loaderBefore)));
      final ArtworkLoadResult? attempt = await loaderDuring?.load(idA, 'p1');
      expect(attempt, anyOf(isNull, isNot(isA<ArtworkBytes>())));

      tokenStore.release();
      await ending;

      expect(bytesAdapter.requested, isEmpty);
      expect(_artworkFilesIn(cacheDirectory), isEmpty);
    });

    test('CF12 (H3-a): un artwork.changed tardío tras cerrar sesión no se '
        'fusiona', () async {
      final ProviderContainer c = await signedIn();
      final ArtworkStore store = c.read(artworkStoreProvider.notifier);
      final int epochBefore = store.epoch;
      await c.read(sessionControllerProvider.notifier).onSessionEnded();

      final bool merged = store.mergeAllIfEpoch(epochBefore, <ServerArtwork>[
        _artworkWithTicket(idA, expiresAt: DateTime.utc(2030)),
      ]);

      expect(merged, isFalse);
      expect(c.read(artworkStoreProvider), isEmpty);
    });

    test('CF14 (RA5-1): una respuesta de biblioteca que llega en la ventana '
        'del cierre no rellena el almacén ni habilita el cargador', () async {
      final _HeldClearTokenStore tokenStore = _HeldClearTokenStore();
      final ProviderContainer c = await signedIn(tokenStore: tokenStore);
      tokenStore.hold();
      final Future<void> ending = c
          .read(sessionControllerProvider.notifier)
          .onSessionEnded();
      await Future<void>.delayed(const Duration(milliseconds: 50));

      // Como un controlador de biblioteca cuya guarda aún vale.
      c.read(artworkStoreProvider.notifier).mergeAll(<ServerArtwork>[
        _artworkWithTicket(idA, expiresAt: DateTime.utc(2030)),
      ]);
      expect(c.read(artworkStoreProvider), isEmpty);
      final ArtworkLoader? loaderDuring = c.read(artworkLoaderProvider);
      expect(loaderDuring, isNull);

      tokenStore.release();
      await ending;

      expect(c.read(artworkStoreProvider), isEmpty);
      expect(bytesAdapter.requested, isEmpty);
      expect(_artworkFilesIn(cacheDirectory), isEmpty);
    });

    test('CF14: la bandera de cierre baja al volver a authRequired y B puede '
        'entrar y cargar', () async {
      final ProviderContainer c = await signedIn();
      await c.read(sessionControllerProvider.notifier).onSessionEnded();
      expect(c.read(sessionEndingProvider), isFalse);

      await signIn(c);
      c
          .read(artworkStoreProvider.notifier)
          .merge(_artworkWithTicket(idB, expiresAt: DateTime.utc(2030)));
      expect(c.read(artworkStoreProvider), isNotEmpty);
      expect(c.read(artworkLoaderProvider), isNotNull);
    });

    test('CF17 (R7-3): resume con RefreshSuccess arranca con el almacen de '
        'caratulas vacio', () async {
      final FakeTokenStore tokenStore = FakeTokenStore();
      final ProviderContainer c = await signedIn(
        tokenStore: tokenStore,
        refreshHandler: ({required String baseUrl, required String refreshToken}) async =>
            const RefreshSuccess(
              RefreshResponse(
                accessToken: 'resumed-access-token',
                tokenType: 'Bearer',
                expiresInSeconds: 900,
                refreshToken: 'rotated-refresh-token',
                refreshExpiresInSeconds: 7776000,
                sessionId: 'session-test',
              ),
            ),
      );
      await c.read(sessionControllerProvider.notifier).onSessionEnded();
      await tokenStore.writeRefreshToken('stored-refresh-token');
      await tokenStore.writeResumeInfo(
        const SessionResumeInfo(
          serverUrl: _serverUrl,
          userId: 'user-joel',
          username: _username,
          displayName: 'Joel',
        ),
      );
      // Una entrada que alguien dejó en el almacén antes del arranque.
      c
          .read(artworkStoreProvider.notifier)
          .merge(_artworkWithTicket(idA, expiresAt: DateTime.utc(2030)));
      expect(c.read(artworkStoreProvider), isNotEmpty);

      await c.read(sessionControllerProvider.notifier).resume();

      expect(
        c.read(sessionControllerProvider).phase,
        ConnectionPhase.authenticated,
      );
      expect(c.read(artworkStoreProvider), isEmpty);
    });

    test('CF15 (R6-1): resume que acaba en RefreshSessionEnded baja la bandera '
        'y B puede entrar y cargar', () async {
      final FakeTokenStore tokenStore = FakeTokenStore();
      final ProviderContainer c = await signedIn(
        tokenStore: tokenStore,
        refreshHandler: ({required String baseUrl, required String refreshToken}) async =>
            const RefreshSessionEnded(),
      );
      await c.read(sessionControllerProvider.notifier).onSessionEnded();
      // Arranque en frío: hay credencial guardada y ningún usuario.
      await tokenStore.writeRefreshToken('stored-refresh-token');
      await tokenStore.writeResumeInfo(
        const SessionResumeInfo(
          serverUrl: _serverUrl,
          userId: 'user-joel',
          username: _username,
          displayName: 'Joel',
        ),
      );

      await c.read(sessionControllerProvider.notifier).resume();

      expect(tokenStore.hasRefreshToken, isFalse);
      expect(c.read(sessionEndingProvider), isFalse);

      await signIn(c);
      c
          .read(artworkStoreProvider.notifier)
          .merge(_artworkWithTicket(idB, expiresAt: DateTime.utc(2030)));
      expect(c.read(artworkStoreProvider), isNotEmpty);
      expect(c.read(artworkLoaderProvider), isNotNull);
    });

    test('CF18: con la caché de carátulas descendiente de la sesión, que el '
        'servidor termine la sesión llega a authRequired', () async {
      final ProviderContainer c = await signedIn(cacheDependsOnSession: true);

      await c.read(sessionControllerProvider.notifier).onSessionEnded();

      final SessionState after = c.read(sessionControllerProvider);
      expect(after.phase, ConnectionPhase.authRequired);
      expect(after.errorMessage, AppStrings.loginSessionEnded);
      expect(c.read(sessionEndingProvider), isFalse);
    });

    test('CF18: con la caché de carátulas descendiente de la sesión, Sign out '
        'llega a authRequired', () async {
      final ProviderContainer c = await signedIn(cacheDependsOnSession: true);

      await c.read(sessionControllerProvider.notifier).signOut();

      expect(
        c.read(sessionControllerProvider).phase,
        ConnectionPhase.authRequired,
      );
      expect(c.read(sessionEndingProvider), isFalse);
    });

    test('CF15 (R6-2, D-300 Q3): si tokenStore.clear() lanza, signOut no lanza, '
        'sale, baja la bandera y deja forgetFailed', () async {
      final _FailingClearTokenStore tokenStore = _FailingClearTokenStore();
      final ProviderContainer c = await signedIn(tokenStore: tokenStore);
      tokenStore.failOnClear = true;

      await c.read(sessionControllerProvider.notifier).signOut();

      expect(c.read(sessionEndingProvider), isFalse);
      final SessionState after = c.read(sessionControllerProvider);
      expect(after.phase, ConnectionPhase.authRequired);
      expect(after.forgetFailed, isTrue);
    });

    test('CL-2: signOut con clear() en retained sale y deja forgetFailed; '
        'con cleared no', () async {
      final _FailingClearTokenStore tokenStore = _FailingClearTokenStore();
      final ProviderContainer c = await signedIn(tokenStore: tokenStore);
      tokenStore.retainOnClear = true;

      await c.read(sessionControllerProvider.notifier).signOut();

      expect(c.read(sessionEndingProvider), isFalse);
      expect(
        c.read(sessionControllerProvider).phase,
        ConnectionPhase.authRequired,
      );
      expect(c.read(sessionControllerProvider).forgetFailed, isTrue);

      final ProviderContainer normal = await signedIn(
        tokenStore: FakeTokenStore(),
      );
      await normal.read(sessionControllerProvider.notifier).signOut();
      expect(normal.read(sessionControllerProvider).forgetFailed, isFalse);
    });

    test('CL-2: changeServer con clear() que lanza o retained termina en '
        'disconnected con forgetFailed', () async {
      for (final bool throwing in <bool>[true, false]) {
        final _FailingClearTokenStore tokenStore = _FailingClearTokenStore();
        final ProviderContainer c = await signedIn(tokenStore: tokenStore);
        tokenStore
          ..failOnClear = throwing
          ..retainOnClear = !throwing;

        await c.read(sessionControllerProvider.notifier).changeServer();

        expect(c.read(sessionEndingProvider), isFalse);
        final SessionState after = c.read(sessionControllerProvider);
        expect(after.phase, ConnectionPhase.disconnected);
        expect(after.server, isNull);
        expect(after.forgetFailed, isTrue);
      }
    });

    test('CL-3: onSessionEnded con retained no marca forgetFailed', () async {
      final _FailingClearTokenStore tokenStore = _FailingClearTokenStore();
      final ProviderContainer c = await signedIn(tokenStore: tokenStore);
      tokenStore.retainOnClear = true;

      await c.read(sessionControllerProvider.notifier).onSessionEnded();

      final SessionState after = c.read(sessionControllerProvider);
      expect(after.phase, ConnectionPhase.authRequired);
      expect(after.forgetFailed, isFalse);
    });

    test('CF15 (H2): si el reinicio lanza, la bandera de cierre baja igual', () async {
      final ProviderContainer c = await signedIn(
        extraOverrides: <Override>[
          toastControllerProvider.overrideWith(_ThrowingDismissToast.new),
        ],
      );

      await expectLater(
        c.read(sessionControllerProvider.notifier).onSessionEnded(),
        throwsA(isA<StateError>()),
      );

      expect(c.read(sessionEndingProvider), isFalse);
    });

    test('CF14 (RA5-1a): una descarga empezada en la ventana y acabada tras '
        'el reinicio no deja ficheros', () async {
      final Completer<void> release = Completer<void>();
      bytesAdapter = _ArtworkAdapter((RequestOptions _) async {
        await release.future;
        return ResponseBody.fromBytes(
          <int>[1, 2, 3],
          200,
          headers: <String, List<String>>{},
        );
      });
      final _HeldClearTokenStore tokenStore = _HeldClearTokenStore();
      final ProviderContainer c = await signedIn(tokenStore: tokenStore);
      tokenStore.hold();
      final Future<void> ending = c
          .read(sessionControllerProvider.notifier)
          .onSessionEnded();
      await Future<void>.delayed(const Duration(milliseconds: 50));
      // El proveedor ya no entrega cargador en la ventana: se construye uno a
      // mano sobre la misma caché, que captura la generación ya subida.
      final ArtworkLoader windowLoader = ArtworkLoader(
        cache: c.read(artworkDiskCacheProvider).requireValue,
        client: c.read(artworkBytesClientProvider),
        resolveUrl: (String id, String profile) =>
            '$_serverUrl/api/v1/media/artwork/$id/$profile?ticket=a',
      );
      final Future<ArtworkLoadResult> inFlight = windowLoader.load(idA, 'p1');
      await Future<void>.delayed(const Duration(milliseconds: 50));

      tokenStore.release();
      await ending;
      release.complete();
      await inFlight;
      await Future<void>.delayed(const Duration(milliseconds: 50));

      expect(_artworkFilesIn(cacheDirectory), isEmpty);
    });
  });

  group('cerrar sesión no deja datos privados detrás (D-03, D-83)', () {
    /// Deja huella en todo lo que pertenece a la persona que entra.
    Future<void> leaveTracesOfCurrentUser() async {
      await notifier().connect(_serverUrl);
      await notifier().signIn(
        username: _username,
        password: _password,
        rememberDevice: true,
      );
      container
          .read(playbackControllerProvider.notifier)
          .playTrack('track-back-in-black');
      final LastFmController lastFm = container.read(
        lastFmControllerProvider.notifier,
      );
      await lastFm.refresh();
      lastFm.setReadiness(PersonalizationReadiness.ready);
      expect(await container.read(mixesProvider.future), hasLength(1));
      expect(container.read(lastFmControllerProvider).username, 'joel');
      container.read(searchQueryControllerProvider.notifier).set('metallica');
      container
          .read(uiFlagsControllerProvider.notifier)
          .setHomeState(SectionLoadState.error);
      container.read(privateSessionControllerProvider.notifier).activate();
      expect(
        container.read(privateSessionControllerProvider.notifier).isActive,
        isTrue,
      );
    }

    Future<void> expectNothingPrivateLeft() async {
      expect(container.read(playbackControllerProvider).currentTrackId, isNull);
      expect(container.read(lastFmControllerProvider).username, isNull);
      // Los mixes y las recomendaciones solo se recalculan cuando se
      // invalidan a mano: si no se hace, la Home del siguiente usuario
      // enseñaría los del anterior.
      expect(
        (await container.read(homeRecommendationsProvider.future)).quickPicks,
        isEmpty,
      );
      expect(await container.read(mixesProvider.future), isEmpty);
      expect(container.read(searchQueryControllerProvider), isEmpty);
      expect(
        container.read(uiFlagsControllerProvider).homeState,
        SectionLoadState.normal,
      );
      expect(
        container.read(privateSessionControllerProvider.notifier).isActive,
        isFalse,
      );
      expect(container.read(sessionControllerProvider).user, isNull);
    }

    test(
      'signOut limpia biblioteca, reproducción, Last.fm y búsqueda',
      () async {
        await leaveTracesOfCurrentUser();

        await notifier().signOut();

        await expectNothingPrivateLeft();
      },
    );

    test('changeServer limpia lo mismo', () async {
      await leaveTracesOfCurrentUser();

      await notifier().changeServer();

      await expectNothingPrivateLeft();
      expect(
        container.read(sessionControllerProvider).phase,
        ConnectionPhase.disconnected,
      );
    });

    test('el aviso en pantalla de quien sale no sigue visible al cerrar sesión '
        'ni al cambiar de servidor', () async {
      for (final bool changeServer in <bool>[false, true]) {
        final ProviderContainer c = _containerWith(_authRequiredHandler);
        addTearDown(c.dispose);
        await c.read(sessionControllerProvider.notifier).connect(_serverUrl);
        await c
            .read(sessionControllerProvider.notifier)
            .signIn(
              username: _username,
              password: _password,
              rememberDevice: true,
            );
        c.read(toastControllerProvider.notifier).show('Requested · Mi canción');

        final SessionController session = c.read(
          sessionControllerProvider.notifier,
        );
        await (changeServer ? session.changeServer() : session.signOut());

        expect(c.read(toastControllerProvider).message, isNull);
      }
    });

    test('una elección de «Needs your pick» en vuelo de A no escribe en el '
        'estado de B', () async {
      final Completer<void> chooseGate = Completer<void>();
      final ProviderContainer c = _containerWith(
        _authRequiredHandler,
        matchingRepository: _GatedMatchingRepository(chooseGate),
      );
      addTearDown(c.dispose);
      await c.read(sessionControllerProvider.notifier).connect(_serverUrl);
      await c
          .read(sessionControllerProvider.notifier)
          .signIn(
            username: _username,
            password: _password,
            rememberDevice: true,
          );
      await c.read(needsPickControllerProvider.notifier).start('t1');
      final Future<bool?> pending = c
          .read(needsPickControllerProvider.notifier)
          .choose('aaaaaaaaaaa');
      await Future<void>.delayed(Duration.zero);

      await c.read(sessionControllerProvider.notifier).signOut();
      chooseGate.complete();
      await pending;

      final NeedsPickState estado = c.read(needsPickControllerProvider);
      expect(estado.status, NeedsPickStatus.idle);
      expect(estado.candidates, isEmpty);
      expect(estado.error, isNull);
    });

    group('Download externo (revisión (i), M1)', () {
      late Completer<void> gate;
      late ProviderContainer c;

      setUp(() async {
        gate = Completer<void>();
        c = _containerWith(
          _authRequiredHandler,
          externalDownloadRepository: FakeExternalDownloadRepository(
            acceptedExternalDownload,
            gate: gate,
          ),
        );
        addTearDown(c.dispose);
        await c.read(sessionControllerProvider.notifier).connect(_serverUrl);
        await c
            .read(sessionControllerProvider.notifier)
            .signIn(
              username: _username,
              password: _password,
              rememberDevice: true,
            );
      });

      test('lo que pidió A no lo hereda B: la fila vuelve a ofrecer Download '
          'tras cerrar sesión', () async {
        gate.complete();
        await c
            .read(externalDownloadControllerProvider.notifier)
            .request(videoId: 'vid-1', title: 'T');
        expect(
          c
              .read(externalDownloadControllerProvider)
              .availabilityByVideoId
              .keys,
          contains('vid-1'),
        );

        await c.read(sessionControllerProvider.notifier).signOut();

        final ExternalDownloadState state = c.read(
          externalDownloadControllerProvider,
        );
        expect(state.availabilityByVideoId, isEmpty);
        expect(state.inFlightVideoIds, isEmpty);
      });

      test('la respuesta de A que llega tras el cambio no toca el estado de '
          'B ni lanza aviso', () async {
        // La pantalla escucha el estado; sin oyente, Riverpod difiere la baja.
        c.listen(externalDownloadControllerProvider, (_, _) {});
        final Future<bool> pending = c
            .read(externalDownloadControllerProvider.notifier)
            .request(videoId: 'vid-1', title: 'T');
        await Future<void>.delayed(Duration.zero);
        await c.read(sessionControllerProvider.notifier).signOut();
        // Riverpod aplica la invalidación en el siguiente turno del bucle.
        await Future<void>.delayed(Duration.zero);
        c.read(toastControllerProvider.notifier).dismiss();

        gate.complete();
        await pending;

        expect(
          c.read(externalDownloadControllerProvider).availabilityByVideoId,
          isEmpty,
        );
        expect(c.read(toastControllerProvider).message, isNull);
      });

      test('M-1: sin nadie escuchando el provider (la búsqueda desmontada), la '
          'respuesta de A tampoco toca el estado de B ni lanza aviso', () async {
        final Future<bool> pending = c
            .read(externalDownloadControllerProvider.notifier)
            .request(videoId: 'vid-1', title: 'T');
        await Future<void>.delayed(Duration.zero);
        await c.read(sessionControllerProvider.notifier).signOut();
        c.read(toastControllerProvider.notifier).dismiss();

        gate.complete();
        await pending;

        expect(c.read(toastControllerProvider).message, isNull);
        expect(
          c.read(externalDownloadControllerProvider).availabilityByVideoId,
          isEmpty,
        );
      });
    });
  });

  group(
    'cerrar sesión para el motor de audio real (auditoría de seguridad: '
    'cruce de datos entre usuarios)',
    () {
      // El defecto que la auditoría confirmó explotable: `signOut` invalidaba
      // `playbackControllerProvider` pero nunca tocaba
      // `realAudioPlaybackProvider`, que vive en el contenedor raíz y
      // sobrevive al cierre de sesión -- el motor seguía con el asset y la
      // URL firmada de quien acababa de salir, y quien entraba después los
      // heredaba con solo pulsar el Play grande de un álbum.
      test(
        'signOut para el motor y olvida la pista cargada',
        () async {
          final FakeRealAudioPlayback fakeRealAudio = FakeRealAudioPlayback();
          final ProviderContainer c = _containerWith(
            _authRequiredHandler,
            realAudioPlayback: fakeRealAudio,
          );
          addTearDown(c.dispose);
          await c.read(sessionControllerProvider.notifier).connect(_serverUrl);
          await c
              .read(sessionControllerProvider.notifier)
              .signIn(
                username: _username,
                password: _password,
                rememberDevice: true,
              );
          // Simula el camino real de `playRealAudioForAsset`: el motor llega
          // a cargar un asset de verdad (lo que deja `hasLoadedTrack` en
          // `true`), no solo que alguien tocara el provider.
          await c
              .read(realAudioPlaybackProvider)
              .play(baseUrl: _serverUrl, assetId: 'asset-from-user-a');
          expect(fakeRealAudio.hasLoadedTrack, isTrue);

          await c.read(sessionControllerProvider.notifier).signOut();

          expect(fakeRealAudio.calls, contains('stop'));
          expect(fakeRealAudio.hasLoadedTrack, isFalse);
        },
      );

      // M31 P8 (ADR-0047 §9.1): la sesión multimedia del sistema también se
      // desmonta al cerrar sesión.
      group('sesión multimedia del sistema', () {
        Track trackOf(String id) => Track(
          id: id,
          title: 'Title $id',
          artistId: 'a',
          artistName: 'Artist',
          albumId: null,
          albumName: null,
          duration: const Duration(minutes: 3),
          artworkId: null,
          trackNumber: 1,
          isExplicit: false,
          variantKey: 'v1',
        );

        Future<ProviderContainer> signedInWithTrack(String trackId) async {
          final ProviderContainer c = _containerWith(
            _authRequiredHandler,
            realAudioPlayback: FakeRealAudioPlayback(),
          );
          addTearDown(c.dispose);
          c.read(mediaSessionBridgeProvider);
          await c.read(sessionControllerProvider.notifier).connect(_serverUrl);
          await c
              .read(sessionControllerProvider.notifier)
              .signIn(
                username: _username,
                password: _password,
                rememberDevice: true,
              );
          c
              .read(playbackControllerProvider.notifier)
              .playTrack(trackId, track: trackOf(trackId));
          await Future<void>.delayed(Duration.zero);
          return c;
        }

        test('signOut vacía la sesión y deja inertes los callbacks', () async {
          final ProviderContainer c = await signedInWithTrack(
            'track-back-in-black',
          );
          final MeloraAudioHandler handler = c.read(
            mediaSessionHandlerProvider,
          );
          expect(handler.mediaItem.value?.id, 'track-back-in-black');
          expect(handler.isAttached, isTrue);

          await c.read(sessionControllerProvider.notifier).signOut();
          await Future<void>.delayed(Duration.zero);

          expect(handler.mediaItem.value, isNull);
          expect(
            handler.playbackState.value.processingState,
            AudioProcessingState.idle,
          );
          expect(handler.isAttached, isFalse);
          await handler.play();
          await handler.skipToNext();
          await handler.customAction('like');
          expect(c.read(playbackControllerProvider).currentTrackId, isNull);
          expect(
            c.read(playbackControllerProvider).playbackState,
            PlaybackState.idle,
          );
        });

        test('tras invalidar el reproductor, play del sistema llega al nuevo', () async {
          final ProviderContainer c = await signedInWithTrack('track-a');
          final MeloraAudioHandler handler = c.read(
            mediaSessionHandlerProvider,
          );
          c.invalidate(playbackControllerProvider);
          await Future<void>.delayed(Duration.zero);
          final PlaybackController fresh = c.read(
            playbackControllerProvider.notifier,
          );
          fresh.playTrack('track-b', track: trackOf('track-b'));
          fresh.pause();
          expect(c.read(playbackControllerProvider).playbackState,
              PlaybackState.paused);

          await handler.play();

          expect(c.read(playbackControllerProvider).playbackState,
              PlaybackState.playing);
        });

        test('tras tearDown un cambio de estado no republica nada', () async {
          final ProviderContainer c = await signedInWithTrack('track-a');
          final MeloraAudioHandler handler = c.read(
            mediaSessionHandlerProvider,
          );
          handler.tearDown();

          // Lo que hace el motor al liberarse al salir de la app.
          c.read(playbackControllerProvider.notifier).pause();
          await Future<void>.delayed(Duration.zero);

          expect(handler.mediaItem.value, isNull);
          expect(
            handler.playbackState.value.processingState,
            AudioProcessingState.idle,
          );
          expect(handler.playbackState.value.controls, isEmpty);
          expect(handler.isAttached, isFalse);
        });

        test('tras tearDown un tick de posición sonando no reengancha', () async {
          final ProviderContainer c = await signedInWithTrack('track-a');
          final MeloraAudioHandler handler = c.read(
            mediaSessionHandlerProvider,
          );
          expect(
            c.read(playbackControllerProvider).playbackState,
            PlaybackState.playing,
          );
          handler.tearDown();
          c.read(mediaSessionBridgeProvider).reset();

          // El tick de 1 s del motor mientras se libera al salir de la app.
          c
              .read(playbackControllerProvider.notifier)
              .seek(const Duration(seconds: 5));
          await Future<void>.delayed(Duration.zero);

          expect(
            c.read(playbackControllerProvider).playbackState,
            PlaybackState.playing,
          );
          expect(handler.isAttached, isFalse);
          expect(handler.mediaItem.value, isNull);
          expect(handler.playbackState.value.controls, isEmpty);
        });

        test('quien entra tras salir publica también la misma pista', () async {
          final ProviderContainer c = await signedInWithTrack('track-a');
          final MeloraAudioHandler handler = c.read(
            mediaSessionHandlerProvider,
          );
          await c.read(sessionControllerProvider.notifier).signOut();
          await c.read(sessionControllerProvider.notifier).connect(_serverUrl);
          await c
              .read(sessionControllerProvider.notifier)
              .signIn(
                username: _username,
                password: _password,
                rememberDevice: true,
              );
          c
              .read(playbackControllerProvider.notifier)
              .playTrack('track-a', track: trackOf('track-a'));
          await Future<void>.delayed(Duration.zero);

          expect(handler.mediaItem.value?.id, 'track-a');
          expect(handler.playbackState.value.controls, isNotEmpty);
        });

        test('el usuario siguiente publica su pista y nada de la anterior', () async {
          final ProviderContainer c = await signedInWithTrack(
            'track-back-in-black',
          );
          final MeloraAudioHandler handler = c.read(
            mediaSessionHandlerProvider,
          );
          await c.read(sessionControllerProvider.notifier).signOut();
          await Future<void>.delayed(Duration.zero);
          expect(handler.mediaItem.value, isNull);

          await c.read(sessionControllerProvider.notifier).connect(_serverUrl);
          await c
              .read(sessionControllerProvider.notifier)
              .signIn(
                username: _username,
                password: _password,
                rememberDevice: true,
              );
          await Future<void>.delayed(Duration.zero);
          // Con sesión pero sin pista el sistema sigue sin ver nada.
          expect(handler.mediaItem.value, isNull);
          expect(handler.isAttached, isFalse);

          c
              .read(playbackControllerProvider.notifier)
              .playTrack('track-rhapsody', track: trackOf('track-rhapsody'));
          await Future<void>.delayed(Duration.zero);

          expect(handler.mediaItem.value?.id, 'track-rhapsody');
          expect(handler.isAttached, isTrue);
        });
      });

      test(
        'changeServer para el motor igual que signOut',
        () async {
          final FakeRealAudioPlayback fakeRealAudio = FakeRealAudioPlayback();
          final ProviderContainer c = _containerWith(
            _authRequiredHandler,
            realAudioPlayback: fakeRealAudio,
          );
          addTearDown(c.dispose);
          await c.read(sessionControllerProvider.notifier).connect(_serverUrl);
          await c
              .read(sessionControllerProvider.notifier)
              .signIn(
                username: _username,
                password: _password,
                rememberDevice: true,
              );
          await c
              .read(realAudioPlaybackProvider)
              .play(baseUrl: _serverUrl, assetId: 'asset-from-user-a');

          await c.read(sessionControllerProvider.notifier).changeServer();

          expect(fakeRealAudio.calls, contains('stop'));
          expect(fakeRealAudio.hasLoadedTrack, isFalse);
        },
      );

      test(
        'signOut no construye el motor si nunca se usó audio real en esta '
        'sesión',
        () async {
          // Sin override de `realAudioPlaybackProvider`: si `signOut` lo
          // leyera sin más, construiría `JustAudioEngine` de verdad (su
          // constructor crea un `AudioPlayer` de `just_audio`, que depende de
          // un `MethodChannel` real) y esta prueba reventaría -- exactamente
          // la razón por la que `PlaybackController` ya evita tocar este
          // provider cuando nunca ha hecho falta.
          final ProviderContainer c = _containerWith(_authRequiredHandler);
          addTearDown(c.dispose);
          await c.read(sessionControllerProvider.notifier).connect(_serverUrl);
          await c
              .read(sessionControllerProvider.notifier)
              .signIn(
                username: _username,
                password: _password,
                rememberDevice: true,
              );

          await c.read(sessionControllerProvider.notifier).signOut();

          expect(
            c.exists(realAudioPlaybackProvider),
            isFalse,
            reason:
                'leer realAudioPlaybackProvider sin que ya exista construye '
                'JustAudioEngine, que depende de un MethodChannel real y '
                'revienta en pruebas que no lo sustituyen',
          );
        },
      );
    },
  );

  group('§8.4 arranque de la app: resume()', () {
    // Hasta la revisión de M4 esta parte no tenía **ninguna** prueba, y es la
    // que decide si el usuario vuelve a escribir su contraseña.
    RefreshResponse refreshResponse() => const RefreshResponse(
      accessToken: 'resumed-access-token',
      tokenType: 'Bearer',
      expiresInSeconds: 900,
      refreshToken: 'rotated-refresh-token',
      refreshExpiresInSeconds: 7776000,
      sessionId: 'session-test',
    );

    SessionResumeInfo resumeInfo() => const SessionResumeInfo(
      serverUrl: _serverUrl,
      userId: 'user-joel',
      username: _username,
      displayName: 'Joel',
    );

    Future<FakeTokenStore> storeWithCredential() async {
      final FakeTokenStore store = FakeTokenStore(
        initialRefreshToken: 'stored-refresh-token',
      );
      await store.writeResumeInfo(resumeInfo());
      return store;
    }

    test('sin credencial guardada no hace nada y no sale a la red', () async {
      final FakeTokenStore store = FakeTokenStore();
      final ProviderContainer c = _containerWith(
        _authRequiredHandler,
        tokenStore: store,
        // El handler por defecto de `refresh` lanza si alguien lo llama: eso
        // es lo que convierte esto en una prueba y no en una formalidad.
      );
      addTearDown(c.dispose);

      await c.read(sessionControllerProvider.notifier).resume();

      expect(c.read(sessionControllerProvider).phase, ConnectionPhase.disconnected);
    });

    test('con credencial y refresco correcto entra sin contraseña', () async {
      final FakeTokenStore store = await storeWithCredential();
      final ProviderContainer c = _containerWith(
        _authRequiredHandler,
        tokenStore: store,
        refreshHandler: ({required String baseUrl, required String refreshToken}) async =>
            RefreshSuccess(refreshResponse()),
      );
      addTearDown(c.dispose);

      await c.read(sessionControllerProvider.notifier).resume();

      final SessionState state = c.read(sessionControllerProvider);
      expect(state.phase, ConnectionPhase.authenticated);
      expect(state.user?.username, _username);
      expect(state.tokens?.accessToken, 'resumed-access-token');
      // La rotación deja una credencial nueva guardada: si se quedara la
      // vieja, el arranque siguiente fallaría.
      expect(store.hasRefreshToken, isTrue);
    });

    test('un 401 borra la credencial y va al login **sin** mensaje de error', () async {
      final FakeTokenStore store = await storeWithCredential();
      final ProviderContainer c = _containerWith(
        _authRequiredHandler,
        tokenStore: store,
        refreshHandler: ({required String baseUrl, required String refreshToken}) async =>
            const RefreshSessionEnded(),
      );
      addTearDown(c.dispose);

      await c.read(sessionControllerProvider.notifier).resume();

      final SessionState state = c.read(sessionControllerProvider);
      expect(state.phase, isNot(ConnectionPhase.authenticated));
      expect(store.hasRefreshToken, isFalse);
      // §8.4: "es lo normal tras 90 días". Asustar al usuario con un error
      // por una caducidad esperada sería un fallo de producto, no de código.
      expect(state.errorMessage, isNull);
    });

    test('un fallo de red conserva la credencial y avisa (R-C6)', () async {
      final FakeTokenStore store = await storeWithCredential();
      final ProviderContainer c = _containerWith(
        _authRequiredHandler,
        tokenStore: store,
        refreshHandler: ({required String baseUrl, required String refreshToken}) async =>
            const RefreshUnavailable(),
      );
      addTearDown(c.dispose);

      await c.read(sessionControllerProvider.notifier).resume();

      final SessionState state = c.read(sessionControllerProvider);
      expect(state.phase, isNot(ConnectionPhase.authenticated));
      // Lo que distingue "tu sesión caducó" de "tu router está apagado". Sin
      // esto, un corte de red borraría un "recuérdame" perfectamente válido.
      expect(
        store.hasRefreshToken,
        isTrue,
        reason: 'un fallo de red no puede borrar la credencial guardada',
      );
      expect(state.errorMessage, AppStrings.loginServerUnreachable);
    });

    test('si el handshake no llega a un servidor utilizable, no refresca', () async {
      final FakeTokenStore store = await storeWithCredential();
      final ProviderContainer c = _containerWith(
        (String baseUrl) async => const HandshakeResult.failure(
          ApiError(code: kApiErrorCodeNetwork),
        ),
        tokenStore: store,
      );
      addTearDown(c.dispose);

      // El handler por defecto de `refresh` lanza: llegar a refrescar con un
      // servidor inalcanzable haría fallar esta prueba, que es justo lo que
      // se quiere.
      await c.read(sessionControllerProvider.notifier).resume();

      expect(c.read(sessionControllerProvider).phase, isNot(ConnectionPhase.authenticated));
      expect(store.hasRefreshToken, isTrue);
    });
  });

  group('ADR-0017 punto 4: el almacén seguro no está disponible', () {
    test(
      'se avisa al usuario de que "Remember this device" no se va a cumplir',
      () async {
        // La decisión del owner (P4) era "no recordar, y decirlo". El código
        // lo hacía y **nada lo comprobaba**: `FakeTokenStore.storageUnavailable`
        // no se ponía a `true` en ninguna prueba. Un requisito que el owner
        // decidió expresamente, sin una sola comprobación.
        final FakeTokenStore store = FakeTokenStore()..storageUnavailable = true;
        final ProviderContainer c = _containerWith(
          _authRequiredHandler,
          tokenStore: store,
        );
        addTearDown(c.dispose);
        await c.read(sessionControllerProvider.notifier).connect(_serverUrl);

        await c
            .read(sessionControllerProvider.notifier)
            .signIn(username: _username, password: _password, rememberDevice: true);

        expect(c.read(sessionControllerProvider).phase, ConnectionPhase.authenticated);
        expect(store.hasRefreshToken, isFalse);
        expect(
          c.read(toastControllerProvider).message,
          AppStrings.accountRememberDeviceUnavailable,
        );
      },
    );

    test('sin marcar la casilla no se avisa de nada', () async {
      final FakeTokenStore store = FakeTokenStore()..storageUnavailable = true;
      final ProviderContainer c = _containerWith(
        _authRequiredHandler,
        tokenStore: store,
      );
      addTearDown(c.dispose);
      await c.read(sessionControllerProvider.notifier).connect(_serverUrl);

      await c
          .read(sessionControllerProvider.notifier)
          .signIn(username: _username, password: _password, rememberDevice: false);

      // No pidió que se recordara, así que no hay promesa incumplida que
      // contarle.
      expect(c.read(toastControllerProvider).message, isNull);
    });
  });

  group('§4 los permisos vienen del servidor, no del usuario de demostración', () {
    test('un oyente entra con siete permisos y ninguno de administración', () async {
      // Hasta M4, **cualquiera** que iniciara sesión heredaba los permisos
      // de Owner del usuario de demostración: la app copiaba `mock_users.joel`
      // y le cambiaba tres campos. No era explotable porque el servidor no
      // autorizaba nada todavía, pero dejaba de ser inofensivo en cuanto
      // hubiera un segundo usuario.
      final ProviderContainer c = _containerWith(
        _authRequiredHandler,
        bootstrapHandler: ({required String baseUrl}) async =>
            BootstrapSuccess(buildBootstrapResponse(role: Role.listener)),
      );
      addTearDown(c.dispose);
      await c.read(sessionControllerProvider.notifier).connect(_serverUrl);

      await c
          .read(sessionControllerProvider.notifier)
          .signIn(username: _username, password: _password, rememberDevice: false);

      final SessionState state = c.read(sessionControllerProvider);
      expect(state.phase, ConnectionPhase.authenticated);
      expect(state.user?.role, Role.listener);
      expect(state.permissions, hasLength(7));
      for (final Permission prohibido in <Permission>[
        Permission.usersRead,
        Permission.invitationsManage,
        Permission.serverSettingsRead,
        Permission.downloadsQueueRead,
        Permission.auditRead,
      ]) {
        expect(state.permissions.contains(prohibido), isFalse, reason: prohibido.name);
      }
    });

    test('la identidad se toma del bootstrap, no de la respuesta del login', () async {
      final ProviderContainer c = _containerWith(
        _authRequiredHandler,
        bootstrapHandler: ({required String baseUrl}) async => BootstrapSuccess(
          buildBootstrapResponse(
            username: 'marta',
            displayName: 'Marta',
            email: 'marta@example.test',
            role: Role.admin,
          ),
        ),
      );
      addTearDown(c.dispose);
      await c.read(sessionControllerProvider.notifier).connect(_serverUrl);

      await c
          .read(sessionControllerProvider.notifier)
          .signIn(username: _username, password: _password, rememberDevice: false);

      final SessionState state = c.read(sessionControllerProvider);
      expect(state.user?.username, 'marta');
      expect(state.user?.email, 'marta@example.test');
      expect(state.user?.role, Role.admin);
    });

    test(
      'si el bootstrap falla no se entra: error visible y sin sesión (P3)',
      () async {
        // La decisión del owner del 2026-09-28. La alternativa era adivinar,
        // y adivinar aquí producía una app que funciona, se ve bien y
        // esconde media instancia sin explicar por qué -- la misma forma del
        // fallo de M4.
        final FakeTokenStore store = FakeTokenStore();
        final ProviderContainer c = _containerWith(
          _authRequiredHandler,
          tokenStore: store,
          bootstrapHandler: ({required String baseUrl}) async =>
              const BootstrapFailure(),
        );
        addTearDown(c.dispose);
        await c.read(sessionControllerProvider.notifier).connect(_serverUrl);

        await c
            .read(sessionControllerProvider.notifier)
            .signIn(username: _username, password: _password, rememberDevice: true);

        final SessionState state = c.read(sessionControllerProvider);
        expect(state.phase, ConnectionPhase.authRequired);
        expect(state.tokens, isNull);
        expect(state.permissions, isEmpty);
        expect(state.errorMessage, AppStrings.loginProfileUnavailable);
        // Y no se guarda credencial de una sesión en la que no se ha
        // llegado a entrar.
        expect(store.hasRefreshToken, isFalse);
      },
    );

    test(
      'si el bootstrap falla, se cierra en el servidor la sesión recién abierta',
      () async {
        // Sin esto, el servidor se queda con una sesión viva que nadie va a
        // usar -- este cliente ya la descartó -- y **cada reintento deja
        // otra**. El usuario acaba viendo su lista de dispositivos llena de
        // fantasmas suyos: la misma basura que el owner encontró en M4,
        // entrando por otra puerta.
        int logouts = 0;
        final ProviderContainer c = _containerWith(
          _authRequiredHandler,
          bootstrapHandler: ({required String baseUrl}) async =>
              const BootstrapFailure(),
          logoutWithTokenHandler: ({
            required String baseUrl,
            required String accessToken,
          }) async {
            logouts++;
          },
        );
        addTearDown(c.dispose);
        await c.read(sessionControllerProvider.notifier).connect(_serverUrl);

        await c
            .read(sessionControllerProvider.notifier)
            .signIn(username: _username, password: _password, rememberDevice: false);

        expect(logouts, 1);
        expect(
          c.read(sessionControllerProvider).phase,
          ConnectionPhase.authRequired,
        );
      },
    );

    test(
      'y si ese cierre también falla, se vuelve al login igualmente',
      () async {
        // Lo normal cuando el bootstrap falló por la red: el logout fallará
        // por lo mismo. Quedarse atascado aquí sería cambiar una sesión
        // huérfana por una app que no responde.
        final ProviderContainer c = _containerWith(
          _authRequiredHandler,
          bootstrapHandler: ({required String baseUrl}) async =>
              const BootstrapFailure(),
          logoutWithTokenHandler: ({
            required String baseUrl,
            required String accessToken,
          }) async {
            throw Exception('sin red');
          },
        );
        addTearDown(c.dispose);
        await c.read(sessionControllerProvider.notifier).connect(_serverUrl);

        await c
            .read(sessionControllerProvider.notifier)
            .signIn(username: _username, password: _password, rememberDevice: false);

        final SessionState state = c.read(sessionControllerProvider);
        expect(state.phase, ConnectionPhase.authRequired);
        expect(state.errorMessage, AppStrings.loginProfileUnavailable);
      },
    );

    test(
      'un conjunto de permisos vacío es vacío, no "finge que eres oyente"',
      () async {
        // Ocho pantallas hacían esa suposición hasta M5. Con permisos de
        // mentira no se notaba; con permisos reales, convertía un usuario
        // sin permisos en uno que parece tenerlos.
        final ProviderContainer c = _containerWith(
          _authRequiredHandler,
          bootstrapHandler: ({required String baseUrl}) async => BootstrapSuccess(
            buildBootstrapResponse(
              role: Role.listener,
              permissions: const <Permission>{},
            ),
          ),
        );
        addTearDown(c.dispose);
        await c.read(sessionControllerProvider.notifier).connect(_serverUrl);

        await c
            .read(sessionControllerProvider.notifier)
            .signIn(username: _username, password: _password, rememberDevice: false);

        final SessionState state = c.read(sessionControllerProvider);
        expect(state.phase, ConnectionPhase.authenticated);
        expect(state.permissions, isEmpty);
      },
    );
  });

  group('D-96: un identificador de aparato, estable entre arranques', () {
    test('el login lo manda, y el segundo login manda el mismo', () async {
      // Que sea **el mismo** es toda la función: un identificador nuevo en
      // cada arranque no agruparía nada, y convertiría cada inicio de sesión
      // en la revocación de una sesión que no es la misma.
      final List<String?> enviados = <String?>[];
      final FakeTokenStore store = FakeTokenStore();
      final ProviderContainer c = _containerWith(
        _authRequiredHandler,
        tokenStore: store,
        loginHandler:
            ({
              required String baseUrl,
              required String username,
              required String password,
              required bool rememberDevice,
              String? deviceName,
              String? platform,
              String? deviceId,
            }) async {
              enviados.add(deviceId);
              return LoginSuccess(buildLoginResponse());
            },
      );
      addTearDown(c.dispose);
      await c.read(sessionControllerProvider.notifier).connect(_serverUrl);

      await c
          .read(sessionControllerProvider.notifier)
          .signIn(username: _username, password: _password, rememberDevice: false);
      await c
          .read(sessionControllerProvider.notifier)
          .signIn(username: _username, password: _password, rememberDevice: false);

      expect(enviados, hasLength(2));
      expect(enviados.first, isNotNull);
      expect(enviados.first, isNotEmpty);
      expect(enviados[1], enviados.first);
      expect(store.deviceId, enviados.first);
    });

    test('sin almacén disponible no se manda ninguno', () async {
      // Mandar uno recién generado que no se ha podido guardar sería peor
      // que no mandar nada: cada arranque parecería un aparato distinto y
      // el servidor revocaría sesiones que no son la misma.
      final List<String?> enviados = <String?>[];
      final FakeTokenStore store = FakeTokenStore()..storageUnavailable = true;
      final ProviderContainer c = _containerWith(
        _authRequiredHandler,
        tokenStore: store,
        loginHandler:
            ({
              required String baseUrl,
              required String username,
              required String password,
              required bool rememberDevice,
              String? deviceName,
              String? platform,
              String? deviceId,
            }) async {
              enviados.add(deviceId);
              return LoginSuccess(buildLoginResponse());
            },
      );
      addTearDown(c.dispose);
      await c.read(sessionControllerProvider.notifier).connect(_serverUrl);

      await c
          .read(sessionControllerProvider.notifier)
          .signIn(username: _username, password: _password, rememberDevice: false);

      expect(enviados.single, isNull);
    });

    test('cerrar sesión no borra el identificador del aparato', () async {
      // No es un dato de la sesión, es del dispositivo. Borrarlo al salir
      // haría que el mismo aparato contara como uno nuevo cada vez, que es
      // exactamente el problema que D-96 resuelve.
      final FakeTokenStore store = FakeTokenStore();
      final ProviderContainer c = _containerWith(
        _authRequiredHandler,
        tokenStore: store,
      );
      addTearDown(c.dispose);
      await c.read(sessionControllerProvider.notifier).connect(_serverUrl);
      await c
          .read(sessionControllerProvider.notifier)
          .signIn(username: _username, password: _password, rememberDevice: true);
      final String? antes = store.deviceId;
      expect(antes, isNotNull);

      await c.read(sessionControllerProvider.notifier).signOut();

      expect(store.deviceId, antes);
      expect(store.hasRefreshToken, isFalse);
    });
  });

  group('D-97: la dirección del servidor se recuerda', () {
    test('conectar con éxito la guarda, aunque no se marque "recordar"', () async {
      final FakeTokenStore store = FakeTokenStore();
      final ProviderContainer c = _containerWith(
        _authRequiredHandler,
        tokenStore: store,
      );
      addTearDown(c.dispose);

      await c.read(sessionControllerProvider.notifier).connect(_serverUrl);

      expect(store.lastServerUrl, _serverUrl);
    });

    test('una dirección que no responde no se recuerda', () async {
      // Recordar un servidor inalcanzable sería recordar un error, y
      // dejaría la pantalla de conexión arrancando con una dirección que ya
      // se sabe que falla.
      final FakeTokenStore store = FakeTokenStore();
      final ProviderContainer c = _containerWith(
        (String baseUrl) async => const HandshakeResult.failure(
          ApiError(code: kApiErrorCodeNetwork),
        ),
        tokenStore: store,
      );
      addTearDown(c.dispose);

      await c.read(sessionControllerProvider.notifier).connect(_serverUrl);

      expect(store.lastServerUrl, isNull);
    });

    test('cerrar sesión la conserva; cambiar de servidor la olvida', () async {
      final FakeTokenStore store = FakeTokenStore();
      final ProviderContainer c = _containerWith(
        _authRequiredHandler,
        tokenStore: store,
      );
      addTearDown(c.dispose);
      await c.read(sessionControllerProvider.notifier).connect(_serverUrl);
      await c
          .read(sessionControllerProvider.notifier)
          .signIn(username: _username, password: _password, rememberDevice: true);

      await c.read(sessionControllerProvider.notifier).signOut();
      expect(
        store.lastServerUrl,
        _serverUrl,
        reason: 'salir de la cuenta no es cambiar de servidor',
      );

      await c.read(sessionControllerProvider.notifier).changeServer();
      expect(store.lastServerUrl, isNull);
    });
  });

  group('CF-6: sesiones de usuarios distintos, con interceptor real', () {
    late List<String> refreshSent;

    RefreshHandler recordingRefresh({
      Future<RefreshResult> Function(String refreshToken)? answer,
    }) =>
        ({required String baseUrl, required String refreshToken}) {
          refreshSent.add('$baseUrl|$refreshToken');
          return answer == null
              ? Future<RefreshResult>.value(const RefreshSessionEnded())
              : answer(refreshToken);
        };

    setUp(() => refreshSent = <String>[]);

    Future<void> signInAs(
      ProviderContainer c, {
      required bool rememberDevice,
    }) => c
        .read(sessionControllerProvider.notifier)
        .signIn(
          username: _username,
          password: _password,
          rememberDevice: rememberDevice,
        );

    test('H5: el refresh token en memoria de A no viaja al servidor 2', () async {
      String who = 'a';
      final ProviderContainer c = _containerWithRealInterceptor(
        transport: (RequestOptions options) => _tokenExpired401(),
        refreshHandler: recordingRefresh(),
        loginHandler: _loginAs(() => who),
        // El servidor 2 responde 401 `auth.token_expired` al bootstrap.
        bootstrap: (ProviderContainer container, String baseUrl) async {
          if (baseUrl == _otherServerUrl) {
            await _probe(container, baseUrl);
          }
          return BootstrapSuccess(buildBootstrapResponse());
        },
      );
      addTearDown(c.dispose);
      final SessionController session = c.read(
        sessionControllerProvider.notifier,
      );

      await session.connect(_serverUrl);
      await signInAs(c, rememberDevice: false);
      await session.changeServer();
      await session.connect(_otherServerUrl);
      who = 'b';
      await signInAs(c, rememberDevice: false);

      expect(
        refreshSent.where((String sent) => sent.contains('refresh-a')),
        isEmpty,
        reason: 'el refresh token de A no puede salir hacia el servidor 2',
      );
    });

    test('H5: tras cambiar de servidor, un 401 no refresca con el token de A', () async {
      final ProviderContainer c = _containerWithRealInterceptor(
        transport: (RequestOptions options) => _tokenExpired401(),
        refreshHandler: recordingRefresh(),
        loginHandler: _loginAs(() => 'a'),
      );
      addTearDown(c.dispose);
      final SessionController session = c.read(
        sessionControllerProvider.notifier,
      );
      await session.connect(_serverUrl);
      await signInAs(c, rememberDevice: false);
      await session.changeServer();
      await session.connect(_otherServerUrl);

      await _probe(c, _otherServerUrl);

      expect(refreshSent, isEmpty);
    });

    test(
      'M2: el refresco de A que termina tras cerrar sesión no deja tokens',
      () async {
        final Completer<void> refreshEntered = Completer<void>();
        final Completer<void> refreshGate = Completer<void>();
        final ProviderContainer c = _containerWithRealInterceptor(
          transport: (RequestOptions options) =>
              options.headers['Authorization'] == 'Bearer late-access'
              ? _ok200()
              : _tokenExpired401(),
          refreshHandler:
              ({required String baseUrl, required String refreshToken}) async {
                refreshSent.add('$baseUrl|$refreshToken');
                refreshEntered.complete();
                await refreshGate.future;
                return RefreshSuccess(
                  _refreshResponseFor('late-access', 'late-refresh'),
                );
              },
          loginHandler: _loginAs(() => 'a'),
        );
        addTearDown(c.dispose);
        final SessionController session = c.read(
          sessionControllerProvider.notifier,
        );
        await session.connect(_serverUrl);
        await signInAs(c, rememberDevice: false);

        final Future<DioException?> late = _probe(c, _serverUrl);
        await refreshEntered.future;
        await session.signOut();
        refreshGate.complete();
        await late;

        final SessionState state = c.read(sessionControllerProvider);
        expect(state.phase, ConnectionPhase.authRequired);
        expect(state.tokens, isNull);
      },
    );

    test(
      'M1/M2: el 401 tardío de una petición lanzada tras el cierre no toca a B',
      () async {
        final Completer<void> gate = Completer<void>();
        String who = 'a';
        final ProviderContainer c = _containerWithRealInterceptor(
          transport: (RequestOptions options) async {
            await gate.future;
            return _tokenExpired401();
          },
          refreshHandler: recordingRefresh(
            answer: (String refreshToken) async => RefreshSuccess(
              _refreshResponseFor('rotated-access', 'rotated-refresh'),
            ),
          ),
          loginHandler: _loginAs(() => who),
        );
        addTearDown(c.dispose);
        final SessionController session = c.read(
          sessionControllerProvider.notifier,
        );
        await session.connect(_serverUrl);
        await signInAs(c, rememberDevice: false);
        await session.signOut();

        // Petición sin sesión, con la época con la que entrará B.
        final Future<DioException?> anonymous = _probe(c, _serverUrl);
        who = 'b';
        await signInAs(c, rememberDevice: false);
        gate.complete();
        await anonymous;

        expect(refreshSent, isEmpty);
        expect(c.read(sessionControllerProvider).tokens?.accessToken, 'access-b');
      },
    );

    test('el mismo usuario sí refresca y reintenta tras rotar sus tokens', () async {
      final ProviderContainer c = _containerWithRealInterceptor(
        transport: (RequestOptions options) =>
            options.headers['Authorization'] == 'Bearer rotated-access'
            ? _ok200()
            : _tokenExpired401(),
        refreshHandler: recordingRefresh(
          answer: (String refreshToken) async => RefreshSuccess(
            _refreshResponseFor('rotated-access', 'rotated-refresh'),
          ),
        ),
        loginHandler: _loginAs(() => 'a'),
      );
      addTearDown(c.dispose);
      await c.read(sessionControllerProvider.notifier).connect(_serverUrl);
      await signInAs(c, rememberDevice: false);

      expect(await _probe(c, _serverUrl), isNull);
      expect(refreshSent, <String>['$_serverUrl|refresh-a']);
      expect(c.read(sessionControllerProvider).tokens?.accessToken, 'rotated-access');
    });
  });

  group('CF-8: una respuesta tardía no actúa sobre la sesión siguiente', () {
    Future<void> signInWith(ProviderContainer c, {required bool remember}) => c
        .read(sessionControllerProvider.notifier)
        .signIn(
          username: _username,
          password: _password,
          rememberDevice: remember,
        );

    void expectInitial(ProviderContainer c) {
      final SessionState state = c.read(sessionControllerProvider);
      expect(state.phase, ConnectionPhase.disconnected);
      expect(state.tokens, isNull);
      expect(state.user, isNull);
      expect(state.server, isNull);
    }

    Future<void> settle() => Future<void>.delayed(Duration.zero);

    test('F1: refreshActiveSessions pendiente + changeServer => initial', () async {
      bool hold = false;
      final Completer<void> gate = Completer<void>();
      final ProviderContainer c = _containerWith(
        _authRequiredHandler,
        sessionsHandler: ({required String baseUrl}) async {
          if (hold) {
            await gate.future;
          }
          return const SessionListSuccess(
            SessionListResponse(items: <SessionListItemResponse>[]),
          );
        },
      );
      addTearDown(c.dispose);
      final SessionController session = c.read(sessionControllerProvider.notifier);
      await session.connect(_serverUrl);
      await signInWith(c, remember: false);
      hold = true;

      final Future<void> refreshing = session.refreshActiveSessions();
      await settle();
      await session.changeServer();
      gate.complete();
      await refreshing;

      expectInitial(c);
    });

    test('F2: login pendiente + changeServer + 200 => almacen vacio y disconnected', () async {
      final Completer<void> gate = Completer<void>();
      final FakeTokenStore store = FakeTokenStore();
      final ProviderContainer c = _containerWith(
        _authRequiredHandler,
        tokenStore: store,
        loginHandler: ({
          required String baseUrl,
          required String username,
          required String password,
          required bool rememberDevice,
          String? deviceName,
          String? platform,
          String? deviceId,
        }) async {
          await gate.future;
          return LoginSuccess(buildLoginResponse());
        },
      );
      addTearDown(c.dispose);
      final SessionController session = c.read(sessionControllerProvider.notifier);
      await session.connect(_serverUrl);

      final Future<void> signingIn = signInWith(c, remember: true);
      await settle();
      await session.changeServer();
      gate.complete();
      await signingIn;

      expect(store.hasRefreshToken, isFalse);
      expectInitial(c);
    });

    test('F2: bootstrap pendiente + changeServer + respuesta => no escribe la credencial', () async {
      final Completer<void> entered = Completer<void>();
      final Completer<void> gate = Completer<void>();
      final FakeTokenStore store = FakeTokenStore();
      final ProviderContainer c = _containerWith(
        _authRequiredHandler,
        tokenStore: store,
        bootstrapHandler: ({required String baseUrl}) async {
          entered.complete();
          await gate.future;
          return BootstrapSuccess(buildBootstrapResponse());
        },
      );
      addTearDown(c.dispose);
      final SessionController session = c.read(sessionControllerProvider.notifier);
      await session.connect(_serverUrl);

      final Future<void> signingIn = signInWith(c, remember: true);
      await entered.future;
      await session.changeServer();
      gate.complete();
      await signingIn;

      expect(store.hasRefreshToken, isFalse);
      expect(store.resumeInfo, isNull);
      expectInitial(c);
    });

    test('F2: login pendiente y otro servidor entretanto => el Bearer no sale hacia el', () async {
      final Completer<void> gate = Completer<void>();
      final List<String> bearerSentTo = <String>[];
      final ProviderContainer c = _containerWithRealInterceptor(
        transport: (RequestOptions options) {
          if (options.headers['Authorization'] != null) {
            bearerSentTo.add(options.uri.toString());
          }
          return _ok200();
        },
        refreshHandler: ({required String baseUrl, required String refreshToken}) async =>
            const RefreshSessionEnded(),
        loginHandler: ({
          required String baseUrl,
          required String username,
          required String password,
          required bool rememberDevice,
          String? deviceName,
          String? platform,
          String? deviceId,
        }) async {
          await gate.future;
          return LoginSuccess(buildLoginResponse());
        },
        bootstrap: (ProviderContainer container, String baseUrl) async {
          await _probe(container, baseUrl);
          return BootstrapSuccess(buildBootstrapResponse());
        },
      );
      addTearDown(c.dispose);
      final SessionController session = c.read(sessionControllerProvider.notifier);
      await session.connect(_serverUrl);

      final Future<void> signingIn = signInWith(c, remember: false);
      await settle();
      await session.changeServer();
      await session.connect(_otherServerUrl);
      gate.complete();
      await signingIn;

      expect(
        bearerSentTo.where((String url) => url.startsWith(_otherServerUrl)),
        isEmpty,
      );
      expect(c.read(sessionControllerProvider).tokens, isNull);
    });

    test('M1: un refresco que vuelve durante el borrado no reescribe la credencial', () async {
      final Completer<void> refreshEntered = Completer<void>();
      final Completer<void> refreshGate = Completer<void>();
      final Completer<void> sweepEntered = Completer<void>();
      final Completer<void> sweepGate = Completer<void>();
      bool firstSweep = true;
      final FakeTokenStore store = FakeTokenStore();
      final Dio dio = createMeloraDio(platformName: 'windows')
        ..httpClientAdapter = _ArtworkAdapter(
          (RequestOptions options) =>
              options.headers['Authorization'] == 'Bearer late-access'
              ? _ok200()
              : _tokenExpired401(),
        );
      final ProviderContainer c = _containerWith(
        _authRequiredHandler,
        tokenStore: store,
        artworkCacheClearer: () async {
          if (firstSweep) {
            firstSweep = false;
            sweepEntered.complete();
            await sweepGate.future;
          }
        },
        refreshHandler:
            ({required String baseUrl, required String refreshToken}) async {
              refreshEntered.complete();
              await refreshGate.future;
              return RefreshSuccess(_refreshResponseFor('late-access', 'late-refresh'));
            },
        extraOverrides: <Override>[sessionDioProvider.overrideWithValue(dio)],
      );
      addTearDown(c.dispose);
      final SessionController session = c.read(sessionControllerProvider.notifier);
      await session.connect(_serverUrl);
      await signInWith(c, remember: true);

      final Future<DioException?> late = _probe(c, _serverUrl);
      await refreshEntered.future;
      final Future<void> closing = session.signOut();
      await sweepEntered.future;
      expect(store.hasRefreshToken, isFalse, reason: 'clear() ya terminó');
      refreshGate.complete();
      await late;
      sweepGate.complete();
      await closing;

      expect(store.hasRefreshToken, isFalse);
    });

    test('M2: onSessionEnded en espera + changeServer terminado => sigue initial', () async {
      final Completer<void> sweepEntered = Completer<void>();
      final Completer<void> sweepGate = Completer<void>();
      bool firstSweep = true;
      final ProviderContainer c = _containerWith(
        _authRequiredHandler,
        artworkCacheClearer: () async {
          if (firstSweep) {
            firstSweep = false;
            sweepEntered.complete();
            await sweepGate.future;
          }
        },
      );
      addTearDown(c.dispose);
      final SessionController session = c.read(sessionControllerProvider.notifier);
      await session.connect(_serverUrl);
      await signInWith(c, remember: false);

      final Future<void> ending = session.onSessionEnded();
      await sweepEntered.future;
      await session.changeServer();
      sweepGate.complete();
      await ending;

      expectInitial(c);
    });

    // CF-9 (M-1, M-2, B-1, B-3): los tramos que CF-8 dejó sin comprobar.
    Future<void> storeResumable(FakeTokenStore store) async {
      await store.writeRefreshToken('stored-refresh-token');
      await store.writeResumeInfo(
        const SessionResumeInfo(
          serverUrl: _serverUrl,
          userId: 'user-joel',
          username: _username,
          displayName: 'Joel',
        ),
      );
    }

    test('CF-9 M-1: changeServer durante la escritura del refresh token => sin resumeInfo', () async {
      final _GatedTokenStore store = _GatedTokenStore();
      final ProviderContainer c = _containerWith(
        _authRequiredHandler,
        tokenStore: store,
      );
      addTearDown(c.dispose);
      final SessionController session = c.read(sessionControllerProvider.notifier);
      await session.connect(_serverUrl);
      store.holdRefreshWrite = true;

      final Future<void> signingIn = signInWith(c, remember: true);
      await store.refreshWriteEntered.future;
      await session.changeServer();
      store.refreshWriteGate.complete();
      await signingIn;

      expect(store.resumeInfo, isNull);
      expectInitial(c);
    });

    test('CF-9 M-2: resume con refresco pendiente + changeServer => almacen vacio y sin tokens', () async {
      final Completer<void> entered = Completer<void>();
      final Completer<void> gate = Completer<void>();
      final FakeTokenStore store = FakeTokenStore();
      await storeResumable(store);
      final ProviderContainer c = _containerWith(
        _authRequiredHandler,
        tokenStore: store,
        refreshHandler: ({required String baseUrl, required String refreshToken}) async {
          entered.complete();
          await gate.future;
          return RefreshSuccess(_refreshResponseFor('late-access', 'late-refresh'));
        },
      );
      addTearDown(c.dispose);
      final SessionController session = c.read(sessionControllerProvider.notifier);

      final Future<void> resuming = session.resume();
      await entered.future;
      await session.changeServer();
      gate.complete();
      await resuming;

      expect(store.hasRefreshToken, isFalse);
      expect(store.resumeInfo, isNull);
      expect(c.read(sessionControllerProvider).tokens, isNull);
    });

    test('CF-9 M-2: resume con bootstrap pendiente + changeServer => no queda authenticated', () async {
      final Completer<void> entered = Completer<void>();
      final Completer<void> gate = Completer<void>();
      final FakeTokenStore store = FakeTokenStore();
      await storeResumable(store);
      final ProviderContainer c = _containerWith(
        _authRequiredHandler,
        tokenStore: store,
        refreshHandler: ({required String baseUrl, required String refreshToken}) async =>
            RefreshSuccess(_refreshResponseFor('resumed-access', 'rotated-refresh')),
        bootstrapHandler: ({required String baseUrl}) async {
          entered.complete();
          await gate.future;
          return BootstrapSuccess(buildBootstrapResponse());
        },
      );
      addTearDown(c.dispose);
      final SessionController session = c.read(sessionControllerProvider.notifier);

      final Future<void> resuming = session.resume();
      await entered.future;
      await session.changeServer();
      gate.complete();
      await resuming;

      expectInitial(c);
    });

    test('CF-10: resume con RefreshSessionEnded tardio + changeServer => no borra la credencial posterior', () async {
      final Completer<void> entered = Completer<void>();
      final Completer<void> gate = Completer<void>();
      final FakeTokenStore store = FakeTokenStore();
      await storeResumable(store);
      final ProviderContainer c = _containerWith(
        _authRequiredHandler,
        tokenStore: store,
        refreshHandler: ({required String baseUrl, required String refreshToken}) async {
          entered.complete();
          await gate.future;
          return const RefreshSessionEnded();
        },
      );
      addTearDown(c.dispose);
      final SessionController session = c.read(sessionControllerProvider.notifier);

      final Future<void> resuming = session.resume();
      await entered.future;
      await session.changeServer();
      await store.writeRefreshToken('other-user-refresh');
      gate.complete();
      await resuming;

      expect(await store.readRefreshToken(), 'other-user-refresh');
      expectInitial(c);
    });

    test('CF-10: resume con RefreshUnavailable tardio + changeServer => no pisa disconnected', () async {
      final Completer<void> entered = Completer<void>();
      final Completer<void> gate = Completer<void>();
      final FakeTokenStore store = FakeTokenStore();
      await storeResumable(store);
      final ProviderContainer c = _containerWith(
        _authRequiredHandler,
        tokenStore: store,
        refreshHandler: ({required String baseUrl, required String refreshToken}) async {
          entered.complete();
          await gate.future;
          return const RefreshUnavailable();
        },
      );
      addTearDown(c.dispose);
      final SessionController session = c.read(sessionControllerProvider.notifier);

      final Future<void> resuming = session.resume();
      await entered.future;
      await session.changeServer();
      gate.complete();
      await resuming;

      expect(c.read(sessionControllerProvider).errorMessage, isNull);
      expectInitial(c);
    });

    test('CF-10: changeServer durante la escritura del refresh token de resume => no queda authenticated', () async {
      final _GatedTokenStore store = _GatedTokenStore();
      await storeResumable(store);
      store.holdRefreshWrite = true;
      final ProviderContainer c = _containerWith(
        _authRequiredHandler,
        tokenStore: store,
        refreshHandler: ({required String baseUrl, required String refreshToken}) async =>
            RefreshSuccess(_refreshResponseFor('resumed-access', 'rotated-refresh')),
      );
      addTearDown(c.dispose);
      final SessionController session = c.read(sessionControllerProvider.notifier);

      final Future<void> resuming = session.resume();
      await store.refreshWriteEntered.future;
      await session.changeServer();
      store.refreshWriteGate.complete();
      await resuming;

      expectInitial(c);
    });

    test('CF-9 B-1:signIn que entra durante clearLastServerUrl => no instala nada', () async {
      final _GatedTokenStore store = _GatedTokenStore();
      final ProviderContainer c = _containerWith(
        _authRequiredHandler,
        tokenStore: store,
      );
      addTearDown(c.dispose);
      final SessionController session = c.read(sessionControllerProvider.notifier);
      await session.connect(_serverUrl);
      store.holdClearLastServerUrl = true;

      final Future<void> changing = session.changeServer();
      await store.clearLastServerUrlEntered.future;
      await signInWith(c, remember: true);

      expect(store.hasRefreshToken, isFalse);
      expect(c.read(sessionControllerProvider).phase, isNot(ConnectionPhase.authenticated));
      expect(c.read(sessionControllerProvider).tokens, isNull);

      store.clearLastServerUrlGate.complete();
      await changing;
      expectInitial(c);
    });

    test('CF-9 B-3: un fallo tardio de signIn no pisa disconnected', () async {
      final Completer<void> gate = Completer<void>();
      final ProviderContainer c = _containerWith(
        _authRequiredHandler,
        loginHandler: ({
          required String baseUrl,
          required String username,
          required String password,
          required bool rememberDevice,
          String? deviceName,
          String? platform,
          String? deviceId,
        }) async {
          await gate.future;
          return const LoginInvalidCredentials();
        },
      );
      addTearDown(c.dispose);
      final SessionController session = c.read(sessionControllerProvider.notifier);
      await session.connect(_serverUrl);

      final Future<void> signingIn = signInWith(c, remember: false);
      await settle();
      await session.changeServer();
      gate.complete();
      await signingIn;

      expectInitial(c);
      expect(c.read(sessionControllerProvider).errorMessage, isNull);
    });

    test('mismo usuario: signIn, resume y refreshActiveSessions siguen igual', () async {
      final FakeTokenStore store = FakeTokenStore();
      final ProviderContainer c = _containerWith(
        _authRequiredHandler,
        tokenStore: store,
        refreshHandler: ({required String baseUrl, required String refreshToken}) async =>
            RefreshSuccess(_refreshResponseFor('resumed-access', 'rotated-refresh')),
      );
      addTearDown(c.dispose);
      final SessionController session = c.read(sessionControllerProvider.notifier);
      await session.connect(_serverUrl);
      await signInWith(c, remember: true);
      expect(c.read(sessionControllerProvider).phase, ConnectionPhase.authenticated);
      expect(c.read(sessionControllerProvider).activeSessions, hasLength(3));

      await session.refreshActiveSessions();
      expect(c.read(sessionControllerProvider).activeSessions, hasLength(3));

      await session.onSessionEnded();
      await store.writeRefreshToken('stored-refresh-token');
      await store.writeResumeInfo(
        const SessionResumeInfo(
          serverUrl: _serverUrl,
          userId: 'user-joel',
          username: _username,
          displayName: 'Joel',
        ),
      );
      await session.resume();
      final SessionState state = c.read(sessionControllerProvider);
      expect(state.phase, ConnectionPhase.authenticated);
      expect(state.tokens?.accessToken, 'resumed-access');
      expect(state.activeSessions, hasLength(3));
    });
  });

  // D-297: cambiar de servidor olvida la sesión (antes se medía lo contrario).
  group('CF-6 punto 4 (medición): changeServer y la credencial recordada', () {
    Future<RefreshResult> Function({
      required String baseUrl,
      required String refreshToken,
    })
    refreshOnlyFor(List<String> sent, String valid) =>
        ({required String baseUrl, required String refreshToken}) async {
          sent.add('$baseUrl|$refreshToken');
          return refreshToken == valid
              ? RefreshSuccess(_refreshResponseFor('resumed', 'rotated'))
              : const RefreshSessionEnded();
        };

    String who = 'a';
    setUp(() => who = 'a');

    Future<BootstrapResult> bootstrapAsWho({required String baseUrl}) async =>
        BootstrapSuccess(
          buildBootstrapResponse(userId: 'user-$who', username: who),
        );

    Future<ProviderContainer> rememberedA(
      FakeTokenStore store, {
      LogoutHandler? logoutHandler,
    }) async {
      final ProviderContainer c = _containerWith(
        _authRequiredHandler,
        tokenStore: store,
        logoutHandler: logoutHandler,
        loginHandler: _loginAs(() => who),
        bootstrapHandler: bootstrapAsWho,
      );
      addTearDown(c.dispose);
      await c.read(sessionControllerProvider.notifier).connect(_serverUrl);
      await c
          .read(sessionControllerProvider.notifier)
          .signIn(username: 'a', password: _password, rememberDevice: true);
      return c;
    }

    test('solo cambiar de servidor (D-297): el almacén queda vacío y resume() no entra', () async {
      final FakeTokenStore store = FakeTokenStore();
      final ProviderContainer c = await rememberedA(store);
      await c.read(sessionControllerProvider.notifier).changeServer();

      expect(store.hasRefreshToken, isFalse);
      expect(store.resumeInfo, isNull);
      expect(store.lastServerUrl, isNull);

      final List<String> sent = <String>[];
      final ProviderContainer restarted = _containerWith(
        _authRequiredHandler,
        tokenStore: store,
        refreshHandler: refreshOnlyFor(sent, 'refresh-a'),
      );
      addTearDown(restarted.dispose);
      await restarted.read(sessionControllerProvider.notifier).resume();

      expect(sent, isEmpty);
      expect(restarted.read(sessionControllerProvider).phase, isNot(ConnectionPhase.authenticated));
    });

    test('logout sale con la sesión de A todavía puesta (su Bearer) y antes de limpiar', () async {
      final FakeTokenStore store = FakeTokenStore();
      String? tokenAtLogout;
      bool storeClearedAtLogout = true;
      late ProviderContainer c;
      c = await rememberedA(
        store,
        logoutHandler: ({required String baseUrl}) async {
          tokenAtLogout = c.read(sessionControllerProvider).tokens?.accessToken;
          storeClearedAtLogout = !store.hasRefreshToken;
        },
      );
      final String? tokenOfA = c.read(sessionControllerProvider).tokens?.accessToken;
      expect(tokenOfA, isNotNull);

      await c.read(sessionControllerProvider.notifier).changeServer();

      expect(tokenAtLogout, tokenOfA);
      expect(storeClearedAtLogout, isFalse);
    });

    testWidgets('con el servidor colgado, changeServer termina a los 2 s y olvida', (
      WidgetTester tester,
    ) async {
      final FakeTokenStore store = FakeTokenStore();
      final Completer<void> never = Completer<void>();
      final ProviderContainer c = await rememberedA(
        store,
        logoutHandler: ({required String baseUrl}) => never.future,
      );
      bool done = false;
      final Future<void> pending = c
          .read(sessionControllerProvider.notifier)
          .changeServer()
          .then((_) => done = true);

      await tester.pump(const Duration(milliseconds: 1900));
      expect(done, isFalse);
      await tester.pump(const Duration(milliseconds: 200));
      await pending;

      expect(done, isTrue);
      expect(store.hasRefreshToken, isFalse);
      expect(store.resumeInfo, isNull);
      expect(c.read(sessionControllerProvider).phase, ConnectionPhase.disconnected);
    });

    test('con logout fallando, changeServer olvida igualmente', () async {
      final FakeTokenStore store = FakeTokenStore();
      final ProviderContainer c = await rememberedA(
        store,
        logoutHandler: ({required String baseUrl}) async =>
            throw StateError('503'),
      );
      await c.read(sessionControllerProvider.notifier).changeServer();

      expect(store.hasRefreshToken, isFalse);
      expect(store.resumeInfo, isNull);
      expect(c.read(sessionControllerProvider).phase, ConnectionPhase.disconnected);
    });

    test('el identificador del aparato sobrevive y no queda refresh token', () async {
      final FakeTokenStore store = FakeTokenStore();
      final ProviderContainer c = await rememberedA(store);
      await store.writeDeviceId('device-1');
      await c.read(sessionControllerProvider.notifier).changeServer();

      expect(store.deviceId, 'device-1');
      expect(store.hasRefreshToken, isFalse);
      expect(c.read(sessionControllerProvider).tokens, isNull);
      expect(await store.readRefreshToken(), isNull);
    });

    test('B entra en el mismo servidor SIN recordar: el almacén no conserva a A', () async {
      final FakeTokenStore store = FakeTokenStore();
      final ProviderContainer c = await rememberedA(store);
      final SessionController session = c.read(sessionControllerProvider.notifier);
      await session.changeServer();
      await session.connect(_serverUrl);
      who = 'b';
      await session.signIn(username: 'b', password: _password, rememberDevice: false);
      expect(c.read(sessionControllerProvider).user?.username, 'b');

      expect(store.hasRefreshToken, isFalse);
      expect(store.resumeInfo, isNull);

      final List<String> sent = <String>[];
      final ProviderContainer restarted = _containerWith(
        _authRequiredHandler,
        tokenStore: store,
        refreshHandler: refreshOnlyFor(sent, 'refresh-a'),
      );
      addTearDown(restarted.dispose);
      await restarted.read(sessionControllerProvider.notifier).resume();

      expect(sent, isEmpty);
      expect(restarted.read(sessionControllerProvider).phase, isNot(ConnectionPhase.authenticated));
    });

    test('B entra en el mismo servidor recordando: el almacén pasa a B', () async {
      final FakeTokenStore store = FakeTokenStore();
      final ProviderContainer c = _containerWith(
        _authRequiredHandler,
        tokenStore: store,
        loginHandler: _loginAs(() => who),
        bootstrapHandler: bootstrapAsWho,
      );
      addTearDown(c.dispose);
      final SessionController session = c.read(sessionControllerProvider.notifier);
      await session.connect(_serverUrl);
      await session.signIn(username: 'a', password: _password, rememberDevice: true);
      await session.changeServer();
      await session.connect(_serverUrl);
      who = 'b';
      await session.signIn(username: 'b', password: _password, rememberDevice: true);

      expect(store.resumeInfo?.username, 'b');

      final List<String> sent = <String>[];
      final ProviderContainer restarted = _containerWith(
        _authRequiredHandler,
        tokenStore: store,
        refreshHandler: refreshOnlyFor(sent, 'refresh-b'),
      );
      addTearDown(restarted.dispose);
      await restarted.read(sessionControllerProvider.notifier).resume();

      expect(sent, <String>['$_serverUrl|refresh-b']);
      expect(restarted.read(sessionControllerProvider).phase, ConnectionPhase.authenticated);
    });
  });
}

/// `FakeTokenStore` con dos esperas retenibles (CF-9): la escritura del refresh
/// token y el borrado de la dirección. Cada una avisa al entrar.
class _GatedTokenStore extends FakeTokenStore {
  bool holdRefreshWrite = false;
  final Completer<void> refreshWriteEntered = Completer<void>();
  final Completer<void> refreshWriteGate = Completer<void>();

  bool holdClearLastServerUrl = false;
  final Completer<void> clearLastServerUrlEntered = Completer<void>();
  final Completer<void> clearLastServerUrlGate = Completer<void>();

  @override
  Future<TokenStoreWriteResult> writeRefreshToken(String refreshToken) async {
    if (holdRefreshWrite) {
      refreshWriteEntered.complete();
      await refreshWriteGate.future;
    }
    return super.writeRefreshToken(refreshToken);
  }

  @override
  Future<void> clearLastServerUrl() async {
    if (holdClearLastServerUrl) {
      clearLastServerUrlEntered.complete();
      await clearLastServerUrlGate.future;
    }
    return super.clearLastServerUrl();
  }
}
