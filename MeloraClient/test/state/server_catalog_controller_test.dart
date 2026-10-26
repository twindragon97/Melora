// Pruebas de `ServerCatalogController` (M6 §6, §7 paso 7): estados
// distintos para loading/loaded/empty/error, paginación que añade sin
// duplicar, una página fallida que conserva lo ya cargado, y limpieza del
// estado al cerrar sesión. Usa `FakeCatalogRepository` (`test/support/`):
// ninguna de estas pruebas depende de que haya un servidor levantado.

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/data/api/bootstrap_result.dart';
import 'package:melora_client/data/api/catalog_repository.dart';
import 'package:melora_client/data/api/catalog_responses.dart';
import 'package:melora_client/data/api/catalog_result.dart';
import 'package:melora_client/data/api/downloads_responses.dart';
import 'package:melora_client/data/api/handshake_repository.dart';
import 'package:melora_client/data/api/handshake_result.dart';
import 'package:melora_client/data/api/login_result.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/state/server_catalog_controller.dart';
import 'package:melora_client/state/session_controller.dart';

import '../support/fake_auth_repository.dart';
import '../support/fake_catalog_repository.dart';
import '../support/fake_handshake_repository.dart';
import '../support/fake_token_store.dart';

const String _serverUrl = 'https://music.melora.io';

ProviderContainer _containerWith({
  GetArtistHandler? getArtistHandler,
  GetAlbumHandler? getAlbumHandler,
}) {
  return ProviderContainer(
    overrides: [
      handshakeRepositoryProvider.overrideWithValue(
        FakeHandshakeRepository(
          (_) async => HandshakeResult.success(buildHandshakeResponse()),
        ),
      ),
      authRepositoryProvider.overrideWithValue(
        FakeAuthRepository(
          ({
            required String baseUrl,
            required String username,
            required String password,
            required bool rememberDevice,
            String? deviceName,
            String? platform,
            String? deviceId,
          }) async => LoginSuccess(buildLoginResponse()),
          bootstrapHandler: ({required String baseUrl}) async =>
              BootstrapSuccess(buildBootstrapResponse()),
        ),
      ),
      tokenStoreProvider.overrideWithValue(FakeTokenStore()),
      catalogRepositoryProvider.overrideWithValue(
        FakeCatalogRepository(
          getArtistHandler: getArtistHandler,
          getAlbumHandler: getAlbumHandler,
        ),
      ),
    ],
  );
}

/// Deja la sesión en `authenticated`, para que `_baseUrl()` del controlador
/// de catálogo tenga de dónde leer.
Future<void> _signIn(ProviderContainer container) async {
  final SessionController session = container.read(
    sessionControllerProvider.notifier,
  );
  await session.connect(_serverUrl);
  await session.signIn(
    username: 'joel',
    password: 'irrelevant',
    rememberDevice: true,
  );
  expect(
    container.read(sessionControllerProvider).phase,
    ConnectionPhase.authenticated,
  );
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  test('X12: un álbum con una fila en Matching no la cuenta también en '
      'Queued (el servidor ya la suma en queued)', () async {
    final ProviderContainer container = _containerWith(
      getAlbumHandler:
          ({required String baseUrl, required String albumId}) async =>
              AlbumDetailSuccess(
                buildAlbumDetailResponse(availability: Availability.matching),
              ),
    );
    addTearDown(container.dispose);
    await _signIn(container);
    await container
        .read(serverCatalogControllerProvider.notifier)
        .loadAlbum('album-1');

    final TrackListDownloadSummary s = container
        .read(serverCatalogControllerProvider)
        .albumDetailTrackList!
        .summary;
    expect(s.matching, 1);
    expect(s.queued, 0);
    // Los chips de _StatusCard suman el total: «Not on your server» no baja de 0.
    final int notAvailable =
        s.total -
        s.available -
        s.downloading -
        s.queued -
        s.needsPick -
        s.failed -
        s.matching;
    expect(notAvailable, 0);
  });

  group('cierre de sesión', () {
    test('signOut vacía el catálogo del servidor cargado', () async {
      final ProviderContainer container = _containerWith(
        getAlbumHandler:
            ({required String baseUrl, required String albumId}) async =>
                AlbumDetailSuccess(buildAlbumDetailResponse()),
      );
      addTearDown(container.dispose);
      await _signIn(container);

      await container
          .read(serverCatalogControllerProvider.notifier)
          .loadAlbum('album-1');
      expect(
        container.read(serverCatalogControllerProvider).albumDetailStatus,
        CatalogDetailStatus.loaded,
      );

      await container.read(sessionControllerProvider.notifier).signOut();

      final ServerCatalogState state = container.read(
        serverCatalogControllerProvider,
      );
      expect(state, const ServerCatalogState.initial());
      expect(state.albumDetailStatus, CatalogDetailStatus.idle);
    });
  });

  // Auditoría de M10: el detalle de álbum y de artista lleva estado privado
  // (guardado, seguido). La respuesta que A pidió y que llega con B dentro
  // no puede aplicarse.
  group('respuesta tardía tras cerrar sesión (auditoría de M10)', () {
    Future<void> signOutAndInAgain(ProviderContainer container) async {
      await container.read(sessionControllerProvider.notifier).signOut();
      await _signIn(container);
    }

    ServerCatalogState catalog(ProviderContainer container) =>
        container.read(serverCatalogControllerProvider);

    ServerCatalogController controllerOf(ProviderContainer container) =>
        container.read(serverCatalogControllerProvider.notifier);

    test('álbum: la respuesta de A que llega con B autenticado no se '
        'aplica', () async {
      final Completer<AlbumDetailResult> sessionAResponse =
          Completer<AlbumDetailResult>();
      int calls = 0;
      final ProviderContainer container = _containerWith(
        getAlbumHandler: ({required baseUrl, required albumId}) {
          calls++;
          return calls == 1
              ? sessionAResponse.future
              : Future<AlbumDetailResult>.value(
                  AlbumDetailSuccess(buildAlbumDetailResponse()),
                );
        },
      );
      addTearDown(container.dispose);
      await _signIn(container);

      final Future<void> loadOfA = controllerOf(container).loadAlbum('album-1');
      await signOutAndInAgain(container);

      sessionAResponse.complete(
        AlbumDetailSuccess(
          buildAlbumDetailResponse(canSaveAlbum: true, isSaved: true),
        ),
      );
      await loadOfA;

      expect(catalog(container), const ServerCatalogState.initial());

      // B abre el mismo álbum: ve lo suyo, no lo de A.
      await controllerOf(container).loadAlbum('album-1');
      expect(catalog(container).albumDetailStatus, CatalogDetailStatus.loaded);
      expect(catalog(container).albumDetailIsSaved, isFalse);
    });

    test('álbum: la respuesta de A tampoco pisa la ya cargada de B', () async {
      final Completer<AlbumDetailResult> sessionAResponse =
          Completer<AlbumDetailResult>();
      int calls = 0;
      final ProviderContainer container = _containerWith(
        getAlbumHandler: ({required baseUrl, required albumId}) {
          calls++;
          return calls == 1
              ? sessionAResponse.future
              : Future<AlbumDetailResult>.value(
                  AlbumDetailSuccess(buildAlbumDetailResponse()),
                );
        },
      );
      addTearDown(container.dispose);
      await _signIn(container);

      final Future<void> loadOfA = controllerOf(container).loadAlbum('album-1');
      await signOutAndInAgain(container);
      await controllerOf(container).loadAlbum('album-1');
      expect(catalog(container).albumDetailIsSaved, isFalse);

      sessionAResponse.complete(
        AlbumDetailSuccess(
          buildAlbumDetailResponse(canSaveAlbum: true, isSaved: true),
        ),
      );
      await loadOfA;

      expect(catalog(container).albumDetailIsSaved, isFalse);
    });

    test('álbum: el fallo tardío de A no deja un error en la pantalla de '
        'B', () async {
      final Completer<AlbumDetailResult> sessionAResponse =
          Completer<AlbumDetailResult>();
      final ProviderContainer container = _containerWith(
        getAlbumHandler: ({required baseUrl, required albumId}) =>
            sessionAResponse.future,
      );
      addTearDown(container.dispose);
      await _signIn(container);

      final Future<void> loadOfA = controllerOf(container).loadAlbum('album-1');
      await signOutAndInAgain(container);

      sessionAResponse.complete(
        const AlbumDetailFailure(CatalogErrorCode.network),
      );
      await loadOfA;

      expect(catalog(container), const ServerCatalogState.initial());
    });

    test('artista: la respuesta de A que llega con B autenticado no se '
        'aplica', () async {
      final Completer<ArtistDetailResult> sessionAResponse =
          Completer<ArtistDetailResult>();
      final ProviderContainer container = _containerWith(
        getArtistHandler: ({required baseUrl, required artistId}) =>
            sessionAResponse.future,
      );
      addTearDown(container.dispose);
      await _signIn(container);

      final Future<void> loadOfA = controllerOf(
        container,
      ).loadArtist('artist-1');
      await signOutAndInAgain(container);

      sessionAResponse.complete(
        const ArtistDetailSuccess(
          ArtistDetailResponse(
            id: 'artist-1',
            name: 'Test Artist',
            albums: <AlbumSummaryResponse>[],
            canFollowArtist: true,
            isFollowed: true,
          ),
        ),
      );
      await loadOfA;

      expect(catalog(container), const ServerCatalogState.initial());
    });

    test('artista: la respuesta de A tampoco pisa la ya cargada de B', () async {
      final Completer<ArtistDetailResult> sessionAResponse =
          Completer<ArtistDetailResult>();
      int calls = 0;
      final ProviderContainer container = _containerWith(
        getArtistHandler: ({required baseUrl, required artistId}) {
          calls++;
          return calls == 1
              ? sessionAResponse.future
              : Future<ArtistDetailResult>.value(
                  const ArtistDetailSuccess(
                    ArtistDetailResponse(
                      id: 'artist-1',
                      name: 'Test Artist',
                      albums: <AlbumSummaryResponse>[],
                      canFollowArtist: true,
                    ),
                  ),
                );
        },
      );
      addTearDown(container.dispose);
      await _signIn(container);

      final Future<void> loadOfA = controllerOf(
        container,
      ).loadArtist('artist-1');
      await signOutAndInAgain(container);
      await controllerOf(container).loadArtist('artist-1');
      expect(catalog(container).artistDetailIsFollowed, isFalse);

      sessionAResponse.complete(
        const ArtistDetailSuccess(
          ArtistDetailResponse(
            id: 'artist-1',
            name: 'Test Artist',
            albums: <AlbumSummaryResponse>[],
            canFollowArtist: true,
            isFollowed: true,
          ),
        ),
      );
      await loadOfA;

      expect(catalog(container).artistDetailIsFollowed, isFalse);
    });
  });

  group('applyDownloadResult (M13, hallazgo del owner): la fila refleja lo que '
      'el servidor ya dijo, sin volver a preguntar nada', () {
    Future<ProviderContainer> loadedAlbum() async {
      final ProviderContainer container = _containerWith(
        getAlbumHandler:
            ({required String baseUrl, required String albumId}) async =>
                AlbumDetailSuccess(buildAlbumDetailResponse()),
      );
      addTearDown(container.dispose);
      await _signIn(container);
      await container
          .read(serverCatalogControllerProvider.notifier)
          .loadAlbum('album-1');
      return container;
    }

    TrackListItem rowOf(ProviderContainer container) => container
        .read(serverCatalogControllerProvider)
        .albumDetailTrackList!
        .items
        .single;

    TrackListDownloadSummary summaryOf(ProviderContainer container) => container
        .read(serverCatalogControllerProvider)
        .albumDetailTrackList!
        .summary;

    // Misma fórmula que `_StatusCard.build` (detail_scaffold.dart): el
    // chip "Not on your server" nunca se guarda, se deriva de lo que sobra.
    int notAvailableOf(TrackListDownloadSummary s) =>
        s.total -
        s.available -
        s.downloading -
        s.queued -
        s.needsPick -
        s.failed;

    // El servidor solo sirve `download` y `cancel_own_request`
    // (`SERVED_ACTIONS`, `interfaces/http/track_row.py`): ninguna fila que
    // salga de `applyDownloadResult` puede ofrecer estas cinco, sin importar
    // qué disponibilidad traiga la respuesta. Si `trackActionsFor` volviera
    // a usarse sin recortar (`_servedActionsFor` en
    // `server_catalog_controller.dart`), esta comprobación es la que debe
    // ponerse roja.
    void expectNoUnservedActions(TrackListItem row) {
      expect(
        row.availableActions,
        isNot(contains(TrackAction.retryDownload)),
        reason: '"try_again" no tiene endpoint propio todavía (M14)',
      );
      expect(
        row.availableActions,
        isNot(contains(TrackAction.reprioritise)),
        reason: 'sin anuncio previo del servidor no se inventa "reprioritize_own"',
      );
      expect(
        row.availableActions,
        isNot(contains(TrackAction.like)),
        reason: 'la fila no traía like/unlike: no se los inventa',
      );
      expect(
        row.availableActions,
        isNot(contains(TrackAction.unlike)),
        reason: 'la fila no traía like/unlike: no se los inventa',
      );
      expect(
        row.availableActions,
        isNot(contains(TrackAction.play)),
        reason: 'el reproductor sigue siendo el simulado de M0',
      );
      expect(
        row.availableActions,
        isNot(contains(TrackAction.addToPlaylist)),
        reason: 'addToPlaylist no tiene endpoint real todavía (M8)',
      );
    }

    test('Download y Cancelar conservan el like que el servidor anunció; una '
        'fila sin like no lo gana', () async {
      Future<ProviderContainer> albumWith(
        List<TrackAction> actions, {
        bool isLiked = false,
      }) async {
        final ProviderContainer container = _containerWith(
          getAlbumHandler: ({required baseUrl, required albumId}) async =>
              AlbumDetailSuccess(
                buildAlbumDetailResponse(
                  availableActions: actions,
                  isLiked: isLiked,
                ),
              ),
        );
        addTearDown(container.dispose);
        await _signIn(container);
        await container
            .read(serverCatalogControllerProvider.notifier)
            .loadAlbum('album-1');
        return container;
      }

      const RequestDownloadResponse queued = RequestDownloadResponse(
        result: DownloadResult.created,
        download: DownloadInfoResponse(
          jobId: 'job-1',
          trackId: 'track-1',
          state: 'queued',
          bytesDone: null,
          bytesTotal: null,
          percent: null,
          speedBps: null,
          etaS: null,
        ),
      );

      final ProviderContainer withLike = await albumWith(<TrackAction>[
        TrackAction.like,
      ]);
      final ServerCatalogController liked = withLike.read(
        serverCatalogControllerProvider.notifier,
      );
      liked.applyDownloadResult('track-1', queued);
      expect(rowOf(withLike).availableActions, contains(TrackAction.like));
      liked.applyCancelResult('track-1');
      expect(rowOf(withLike).availableActions, contains(TrackAction.like));

      // El servidor anuncia un único `like` para los dos sentidos: en una
      // fila ya likeada lo que debe seguir ofreciéndose es `unlike`.
      final ProviderContainer alreadyLiked = await albumWith(<TrackAction>[
        TrackAction.like,
      ], isLiked: true);
      final ServerCatalogController likedController = alreadyLiked.read(
        serverCatalogControllerProvider.notifier,
      );
      likedController.applyDownloadResult('track-1', queued);
      expect(rowOf(alreadyLiked).availableActions, contains(TrackAction.unlike));
      likedController.applyCancelResult('track-1');
      expect(rowOf(alreadyLiked).availableActions, contains(TrackAction.unlike));

      final ProviderContainer withoutLike = await albumWith(<TrackAction>[]);
      withoutLike
          .read(serverCatalogControllerProvider.notifier)
          .applyDownloadResult('track-1', queued);
      expect(
        rowOf(withoutLike).availableActions,
        isNot(contains(TrackAction.like)),
      );
    });

    test('una fila que el servidor ya anunciaba con reprioritise la conserva '
        'al pasar a queued; una que no, no la gana (M15)', () async {
      const RequestDownloadResponse queued = RequestDownloadResponse(
        result: DownloadResult.created,
        download: DownloadInfoResponse(
          jobId: 'job-1',
          trackId: 'track-1',
          state: 'queued',
          bytesDone: null,
          bytesTotal: null,
          percent: null,
          speedBps: null,
          etaS: null,
        ),
      );
      Future<ProviderContainer> albumWith(List<TrackAction> actions) async {
        final ProviderContainer container = _containerWith(
          getAlbumHandler: ({required baseUrl, required albumId}) async =>
              AlbumDetailSuccess(
                buildAlbumDetailResponse(availableActions: actions),
              ),
        );
        addTearDown(container.dispose);
        await _signIn(container);
        await container
            .read(serverCatalogControllerProvider.notifier)
            .loadAlbum('album-1');
        return container;
      }

      final ProviderContainer announced = await albumWith(<TrackAction>[
        TrackAction.reprioritise,
      ]);
      announced
          .read(serverCatalogControllerProvider.notifier)
          .applyDownloadResult('track-1', queued);
      expect(
        rowOf(announced).availableActions,
        contains(TrackAction.reprioritise),
      );

      final ProviderContainer silent = await albumWith(<TrackAction>[]);
      silent
          .read(serverCatalogControllerProvider.notifier)
          .applyDownloadResult('track-1', queued);
      expect(
        rowOf(silent).availableActions,
        isNot(contains(TrackAction.reprioritise)),
      );
    });

    test('el álbum arranca con la fila en notAvailable (control)', () async {
      final ProviderContainer container = await loadedAlbum();
      expect(rowOf(container).availability, Availability.notAvailable);
    });

    test(
      'el assetId del Track viene de la fila (item.assetId), no de track '
      '(P7, M17): el servidor manda `audio` en el item, nunca dentro de '
      '`track`',
      () async {
        final ProviderContainer container = _containerWith(
          getAlbumHandler:
              ({required String baseUrl, required String albumId}) async =>
                  AlbumDetailSuccess(
                    buildAlbumDetailResponse(
                      availability: Availability.available,
                      assetId: 'asset-42',
                    ),
                  ),
        );
        addTearDown(container.dispose);
        await _signIn(container);
        await container
            .read(serverCatalogControllerProvider.notifier)
            .loadAlbum('album-1');

        expect(rowOf(container).track.assetId, 'asset-42');
      },
    );

    test(
      'la duración medida del fichero (audio.duration_ms, D-126) gana sobre '
      'la del catálogo cuando el servidor la manda',
      () async {
        final ProviderContainer container = _containerWith(
          getAlbumHandler:
              ({required String baseUrl, required String albumId}) async =>
                  AlbumDetailSuccess(
                    // Catálogo: 200000 ms (fixture); fichero: 208409 ms --
                    // dos números distintos a propósito, para que la prueba
                    // distinga de verdad cuál de los dos ganó.
                    buildAlbumDetailResponse(measuredDurationMs: 208409),
                  ),
        );
        addTearDown(container.dispose);
        await _signIn(container);
        await container
            .read(serverCatalogControllerProvider.notifier)
            .loadAlbum('album-1');

        final TrackListItem row = rowOf(container);
        expect(row.duration, const Duration(milliseconds: 208409));
        expect(row.track.duration, const Duration(milliseconds: 208409));
      },
    );

    test(
      'sin audio.duration_ms (pista sin descargar, nada que medir) se usa '
      'la duración del catálogo',
      () async {
        final ProviderContainer container = await loadedAlbum();

        final TrackListItem row = rowOf(container);
        expect(row.duration, const Duration(milliseconds: 200000));
        expect(row.track.duration, const Duration(milliseconds: 200000));
      },
    );

    test(
      'created: la fila pasa a lo que diga download.state (queued)',
      () async {
        final ProviderContainer container = await loadedAlbum();

        container
            .read(serverCatalogControllerProvider.notifier)
            .applyDownloadResult(
              'track-1',
              const RequestDownloadResponse(
                result: DownloadResult.created,
                download: DownloadInfoResponse(
                  jobId: 'job-1',
                  trackId: 'track-1',
                  state: 'queued',
                  bytesDone: null,
                  bytesTotal: null,
                  percent: null,
                  speedBps: null,
                  etaS: null,
                ),
              ),
            );

        final TrackListItem row = rowOf(container);
        expect(row.availability, Availability.queued);
        expect(
          row.downloadProgress,
          isNull,
          reason: 'D-37: sin percent/speed/eta reales no se finge una barra',
        );
        expect(row.availableActions, contains(TrackAction.cancelDownload));
        expect(
          row.availableActions,
          isNot(contains(TrackAction.reprioritise)),
          reason:
              'una fila optimista sin "reprioritize_own" anunciado '
              'no lo gana: ofrecerlo sería un botón que '
              'promete repriorizar sin que ningún POST lo cumpla',
        );
        expectNoUnservedActions(row);

        // El hallazgo del owner: el resumen de la cabecera tiene que moverse
        // con la fila, no quedarse diciendo "1 Not on your server" mientras
        // la fila ya dice "Queued".
        final TrackListDownloadSummary summary = summaryOf(container);
        expect(
          summary.total,
          1,
          reason: 'una fila que cambia de estado sigue siendo la misma pista',
        );
        expect(summary.queued, 1);
        expect(summary.available, 0);
        expect(notAvailableOf(summary), 0);
      },
    );

    test('joined: ya había un job en marcha -> downloading', () async {
      final ProviderContainer container = await loadedAlbum();

      container
          .read(serverCatalogControllerProvider.notifier)
          .applyDownloadResult(
            'track-1',
            const RequestDownloadResponse(
              result: DownloadResult.joined,
              download: DownloadInfoResponse(
                jobId: 'job-1',
                trackId: 'track-1',
                state: 'downloading',
                bytesDone: null,
                bytesTotal: null,
                percent: null,
                speedBps: null,
                etaS: null,
              ),
            ),
          );

      final TrackListItem row = rowOf(container);
      expect(row.availability, Availability.downloading);
      expect(row.availableActions, contains(TrackAction.cancelDownload));
      expect(
        row.availableActions,
        isNot(contains(TrackAction.reprioritise)),
        reason: 'downloading no ofrece reprioritise, solo queued',
      );
      expectNoUnservedActions(row);
    });

    test(
      'already_in_pool: "On your server" -- el servidor dice que ya la tiene',
      () async {
        final ProviderContainer container = await loadedAlbum();

        container
            .read(serverCatalogControllerProvider.notifier)
            .applyDownloadResult(
              'track-1',
              const RequestDownloadResponse(
                result: DownloadResult.alreadyInPool,
                track: TrackResponse(
                  id: 'track-1',
                  title: 'Test Track',
                  artists: <TrackArtistResponse>[],
                  album: TrackAlbumRefResponse(
                    albumId: 'album-1',
                    title: 'Test Album',
                    artwork: null,
                  ),
                  durationMs: 200000,
                  isrc: null,
                  variant: TrackVariantResponse(
                    versionType: 'original',
                    explicitness: 'clean',
                    versionLabel: null,
                    remasterYear: null,
                    isOfficialAudio: true,
                  ),
                  variantKey: 'variant-key-1',
                  availability: SharedTrackAvailability.available,
                  artwork: null,
                ),
              ),
            );

        final TrackListItem row = rowOf(container);
        expect(row.availability, Availability.available);
        expectNoUnservedActions(row);
        expect(
          row.availableActions,
          isEmpty,
          reason:
              '`available` no tiene ninguna acción en SERVED_ACTIONS: la '
              'tabla de ADR-0011 §10.6 le daría play/add_to_queue/like/'
              'add_to_playlist, pero ninguno tiene un POST real detrás en '
              'M13, así que el servidor no los anuncia y esta fila tampoco',
        );

        final TrackListDownloadSummary summary = summaryOf(container);
        expect(summary.total, 1);
        expect(summary.available, 1);
        expect(summary.queued, 0);
        expect(notAvailableOf(summary), 0);
      },
    );

    test(
      'queued -> available: el origen baja a 0 y no solo el destino sube a 1 '
      '(el owner vuelve a pulsar Download y el servidor ya la tiene)',
      () async {
        final ProviderContainer container = await loadedAlbum();
        final ServerCatalogController controller = container.read(
          serverCatalogControllerProvider.notifier,
        );

        // Primero: la fila pasa de `notAvailable` (sin contador) a `queued`
        // (con contador), igual que el test de `created` de arriba.
        controller.applyDownloadResult(
          'track-1',
          const RequestDownloadResponse(
            result: DownloadResult.created,
            download: DownloadInfoResponse(
              jobId: 'job-1',
              trackId: 'track-1',
              state: 'queued',
              bytesDone: null,
              bytesTotal: null,
              percent: null,
              speedBps: null,
              etaS: null,
            ),
          ),
        );
        expect(summaryOf(container).queued, 1);

        // Segundo: el owner vuelve a pulsar Download y el servidor dice que
        // ya la tiene. La fila pasa de `queued` a `available` -- las dos
        // puntas de esta transición **sí** tienen contador propio, así que
        // es la única forma de que una mutación que anule el decremento
        // (`delta -= 1` -> `delta -= 0`) se note: sin el decremento,
        // `queued` se quedaría en 1 para siempre aunque `available` suba.
        controller.applyDownloadResult(
          'track-1',
          const RequestDownloadResponse(
            result: DownloadResult.alreadyInPool,
            track: TrackResponse(
              id: 'track-1',
              title: 'Test Track',
              artists: <TrackArtistResponse>[],
              album: TrackAlbumRefResponse(
                albumId: 'album-1',
                title: 'Test Album',
                artwork: null,
              ),
              durationMs: 200000,
              isrc: null,
              variant: TrackVariantResponse(
                versionType: 'original',
                explicitness: 'clean',
                versionLabel: null,
                remasterYear: null,
                isOfficialAudio: true,
              ),
              variantKey: 'variant-key-1',
              availability: SharedTrackAvailability.available,
              artwork: null,
            ),
          ),
        );

        final TrackListDownloadSummary summary = summaryOf(container);
        expect(
          summary.queued,
          0,
          reason: 'el origen tiene que bajar, no solo quedarse',
        );
        expect(summary.available, 1);
        expect(summary.total, 1);
        expect(notAvailableOf(summary), 0);
      },
    );

    test(
      'previous_failure_skipped: dice que falló, no finge un reintento',
      () async {
        final ProviderContainer container = await loadedAlbum();

        container
            .read(serverCatalogControllerProvider.notifier)
            .applyDownloadResult(
              'track-1',
              const RequestDownloadResponse(
                result: DownloadResult.previousFailureSkipped,
                download: DownloadInfoResponse(
                  jobId: 'job-1',
                  trackId: 'track-1',
                  state: 'failed',
                  bytesDone: null,
                  bytesTotal: null,
                  percent: null,
                  speedBps: null,
                  etaS: null,
                ),
              ),
            );

        final TrackListItem row = rowOf(container);
        expect(row.availability, Availability.failed);
        expectNoUnservedActions(row);
        expect(
          row.availableActions,
          isNot(contains(TrackAction.choosePick)),
          reason: '`failed` nunca ofrece choosePick, eso es de `needsPick`',
        );
        expect(
          row.availableActions,
          isEmpty,
          reason:
              '"try_again" no está en SERVED_ACTIONS (docstring de '
              'track_row.py: pedirlo exige el campo `on_failed`, que este '
              'cliente no manda todavía) -- ofrecer retryDownload aquí es '
              'justo el botón que promete un reintento que nadie ejecuta',
        );
      },
    );

    test('pista que no está en el álbum cargado: no hace nada', () async {
      final ProviderContainer container = await loadedAlbum();

      container
          .read(serverCatalogControllerProvider.notifier)
          .applyDownloadResult(
            'track-que-no-esta-en-este-album',
            const RequestDownloadResponse(
              result: DownloadResult.created,
              download: DownloadInfoResponse(
                jobId: 'job-9',
                trackId: 'track-que-no-esta-en-este-album',
                state: 'queued',
                bytesDone: null,
                bytesTotal: null,
                percent: null,
                speedBps: null,
                etaS: null,
              ),
            ),
          );

      expect(rowOf(container).availability, Availability.notAvailable);
    });
  });

  group('relectura del álbum frente a Download (M19 C8a: sin sondeo)', () {
    TrackListItem rowOf(ProviderContainer container) => container
        .read(serverCatalogControllerProvider)
        .albumDetailTrackList!
        .items
        .single;

    test('respuesta de sondeo en vuelo desde antes de pulsar Download: no '
        'pisa la fila recién pedida', () async {
      int calls = 0;
      final Completer<AlbumDetailResult> staleResponse =
          Completer<AlbumDetailResult>();
      final ProviderContainer container = _containerWith(
        getAlbumHandler: ({required baseUrl, required albumId}) async {
          calls++;
          if (calls == 1) {
            return AlbumDetailSuccess(buildAlbumDetailResponse());
          }
          // La segunda llamada simula el sondeo que ya estaba en vuelo
          // *antes* de que el owner pulsara Download: no se resuelve
          // todavía.
          return staleResponse.future;
        },
      );
      addTearDown(container.dispose);
      await _signIn(container);

      final ServerCatalogController controller = container.read(
        serverCatalogControllerProvider.notifier,
      );
      await controller.loadAlbum('album-1');
      expect(rowOf(container).availability, Availability.notAvailable);

      final Future<void> inFlightPoll = controller.loadAlbum('album-1');

      controller.applyDownloadResult(
        'track-1',
        const RequestDownloadResponse(
          result: DownloadResult.created,
          download: DownloadInfoResponse(
            jobId: 'job-1',
            trackId: 'track-1',
            state: 'queued',
            bytesDone: null,
            bytesTotal: null,
            percent: null,
            speedBps: null,
            etaS: null,
          ),
        ),
      );
      expect(rowOf(container).availability, Availability.queued);

      // La respuesta vieja llega ahora: se calculó con datos de antes
      // de pedir la descarga.
      staleResponse.complete(AlbumDetailSuccess(buildAlbumDetailResponse()));
      await inFlightPoll;

      expect(
        rowOf(container).availability,
        Availability.queued,
        reason:
            'una respuesta más vieja que la escritura optimista no '
            'puede devolver la fila a "Not on your server"',
      );
    });
  });
}
