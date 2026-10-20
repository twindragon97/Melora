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
import 'package:melora_client/domain/bulk.dart';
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

/// Nunca dispara -- es el override por defecto de `albumPollSchedulerProvider`
/// en los tests que no ejercitan el sondeo. Sin esto, cualquier prueba que
/// deje una fila en `queued`/`downloading` (por ejemplo, el grupo de
/// `applyDownloadResult`) programaría un `Timer` real de 10 s
/// (`kAlbumPollInterval`) con el planificador de producción, que
/// sobreviviría al `container.dispose()` de la prueba.
void _noAlbumPolling(Duration delay, void Function() onElapsed) {}

ProviderContainer _containerWith({
  GetArtistHandler? getArtistHandler,
  GetAlbumHandler? getAlbumHandler,
  AlbumPollScheduler? albumPollScheduler,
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
      albumPollSchedulerProvider.overrideWithValue(
        albumPollScheduler ?? _noAlbumPolling,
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


/// Planificador manual del sondeo de álbum (ADR-0009 §1): en vez de un
/// `Timer` real de 10 s, guarda cada tick programado y deja que el test
/// decida cuándo "pasa" -- mismo patrón que `_ManualScheduler` de
/// `playback_controller_test.dart`, adaptado para poder inspeccionar varios
/// ticks en cola (aquí puede quedar uno pendiente mientras el test pausa o
/// reanuda el ciclo de vida).
class _ManualAlbumPollScheduler {
  final List<Duration> delays = <Duration>[];
  final List<void Function()> _pending = <void Function()>[];

  void call(Duration delay, void Function() onElapsed) {
    delays.add(delay);
    _pending.add(onElapsed);
  }

  bool get isEmpty => _pending.isEmpty;
  int get pendingCount => _pending.length;

  /// Dispara el tick más antiguo programado, como si su `delay` ya hubiera
  /// pasado, y deja que el `Future` que desencadena (`loadAlbum`, dentro de
  /// `_onAlbumPollTick`) progrese del todo antes de devolver el control al
  /// test. El reloj de producción (`kAlbumPollInterval`) nunca corre en
  /// este archivo: el tiempo lo avanza este planificador, a voluntad del
  /// test.
  Future<void> fireOldest() async {
    final void Function() callback = _pending.removeAt(0);
    delays.removeAt(0);
    callback();
    await pumpEventQueue();
  }
}

void main() {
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
        reason: '"reprioritize_own" no está en SERVED_ACTIONS (bulk, M14)',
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
              'el servidor no sirve "reprioritize_own" todavía '
              '(SERVED_ACTIONS, track_row.py): ofrecerlo sería un botón que '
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

  group('sondeo del álbum (ADR-0009 §1, el owner se queda mirando "Queued" '
      'eternamente aunque el job ya haya terminado)', () {
    TrackListItem rowOf(ProviderContainer container) => container
        .read(serverCatalogControllerProvider)
        .albumDetailTrackList!
        .items
        .single;

    test('sin filas vivas, loadAlbum no programa ningún sondeo', () async {
      final _ManualAlbumPollScheduler scheduler = _ManualAlbumPollScheduler();
      final ProviderContainer container = _containerWith(
        getAlbumHandler: ({required baseUrl, required albumId}) async =>
            AlbumDetailSuccess(buildAlbumDetailResponse()),
        albumPollScheduler: scheduler.call,
      );
      addTearDown(container.dispose);
      await _signIn(container);

      await container
          .read(serverCatalogControllerProvider.notifier)
          .loadAlbum('album-1');

      expect(rowOf(container).availability, Availability.notAvailable);
      expect(
        scheduler.isEmpty,
        isTrue,
        reason:
            'un álbum sin nada en curso no debe generar ni una petición '
            'extra',
      );
    });

    test('una fila viva se consulta y acaba en su estado final, y el sondeo '
        'se para solo', () async {
      int calls = 0;
      final _ManualAlbumPollScheduler scheduler = _ManualAlbumPollScheduler();
      final ProviderContainer container = _containerWith(
        getAlbumHandler: ({required baseUrl, required albumId}) async {
          calls++;
          // La primera carga ya encuentra la pista `queued` (p. ej. el
          // owner la pidió y volvió a entrar); la segunda llamada es el
          // propio sondeo, y para entonces el servidor ya terminó.
          return AlbumDetailSuccess(
            buildAlbumDetailResponse(
              availability: calls == 1
                  ? Availability.downloading
                  : Availability.available,
            ),
          );
        },
        albumPollScheduler: scheduler.call,
      );
      addTearDown(container.dispose);
      await _signIn(container);

      final ServerCatalogController controller = container.read(
        serverCatalogControllerProvider.notifier,
      );
      // Equivalente a que la pantalla de álbum haya hecho
      // `setAlbumPollingTarget('album-1')` en su `initState`.
      controller.setAlbumPollingTarget('album-1');
      await controller.loadAlbum('album-1');
      expect(rowOf(container).availability, Availability.downloading);
      expect(
        scheduler.delays,
        <Duration>[kLivePollInterval],
        reason:
            'D-222: el sondeo con algo vivo va a 2 s, no al tope de 10 s '
            'directamente',
      );

      await scheduler.fireOldest();

      expect(calls, 2);
      expect(rowOf(container).availability, Availability.available);
      expect(
        scheduler.isEmpty,
        isTrue,
        reason: 'todas las filas en estado terminal: se para solo',
      );
    });

    test('pausar el ciclo de vida deja de consultar', () async {
      int calls = 0;
      final _ManualAlbumPollScheduler scheduler = _ManualAlbumPollScheduler();
      final ProviderContainer container = _containerWith(
        getAlbumHandler: ({required baseUrl, required albumId}) async {
          calls++;
          return AlbumDetailSuccess(
            buildAlbumDetailResponse(availability: Availability.queued),
          );
        },
        albumPollScheduler: scheduler.call,
      );
      addTearDown(container.dispose);
      await _signIn(container);

      final ServerCatalogController controller = container.read(
        serverCatalogControllerProvider.notifier,
      );
      controller.setAlbumPollingTarget('album-1');
      await controller.loadAlbum('album-1');
      expect(calls, 1);
      expect(scheduler.pendingCount, 1);

      controller.pauseAlbumPolling();
      // El tick seguía en la cola del planificador manual -- nada lo
      // "canceló" de verdad, mismo contrato que `PlaybackScheduler`/
      // `ToastScheduler` (no son `Timer`s cancelables) -- así que
      // dispararlo con la pantalla en pausa tiene que ser un no-op.
      await scheduler.fireOldest();
      expect(
        calls,
        1,
        reason: 'pausado, el tick que ya estaba en la cola no debe hacer red',
      );

      controller.resumeAlbumPolling();
      await pumpEventQueue();
      expect(
        calls,
        2,
        reason:
            'reanudar consulta una vez de inmediato (el dato es viejo por '
            'definición)',
      );
    });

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

    test(
      'pedir otra descarga con una fila ya viva no deja dos temporizadores '
      'corriendo en paralelo (camino A de la revisión M13 B2): el tick '
      'viejo, agendado antes del segundo Download, tiene que ser un no-op',
      () async {
        int calls = 0;
        final _ManualAlbumPollScheduler scheduler = _ManualAlbumPollScheduler();
        final ProviderContainer container = _containerWith(
          getAlbumHandler: ({required baseUrl, required albumId}) async {
            calls++;
            return AlbumDetailSuccess(
              buildAlbumDetailResponse(availability: Availability.queued),
            );
          },
          albumPollScheduler: scheduler.call,
        );
        addTearDown(container.dispose);
        await _signIn(container);

        final ServerCatalogController controller = container.read(
          serverCatalogControllerProvider.notifier,
        );
        controller.setAlbumPollingTarget('album-1');
        await controller.loadAlbum('album-1');
        expect(calls, 1);
        expect(
          scheduler.pendingCount,
          1,
          reason: 'la primera carga, con una fila queued, arranca una cadena',
        );

        // Segundo Download sobre la misma fila mientras el primer tick
        // sigue pendiente: el hallazgo de la revisión es que esto programaba
        // una SEGUNDA cadena en vez de invalidar la primera.
        controller.applyDownloadResult(
          'track-1',
          const RequestDownloadResponse(
            result: DownloadResult.created,
            download: DownloadInfoResponse(
              jobId: 'job-2',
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
        expect(
          scheduler.pendingCount,
          2,
          reason:
              'el planificador manual no cancela de verdad -- mismo '
              'contrato que el de producción -- así que el segundo '
              '`schedule()` deja un tick más en la cola. La invariante no '
              'se ve aquí: se ve en que el viejo, al disparar, no toque '
              'la red (abajo).',
        );

        // El tick viejo (agendado antes del segundo Download) dispara
        // primero: con la invariante "uno como mucho", su generación ya
        // quedó obsoleta al programar el segundo, así que no debe tocar
        // la red.
        await scheduler.fireOldest();
        expect(
          calls,
          1,
          reason:
              'el tick viejo es un no-op: solo la cadena más reciente está '
              'viva. Sin subir `_pollGeneration` al programar el segundo '
              'tick, este también dispararía `loadAlbum` y habría dos '
              'peticiones por intervalo en vez de una',
        );

        // El tick nuevo sí es el vivo, y sí consulta al servidor.
        await scheduler.fireOldest();
        expect(calls, 2);
      },
    );

    test(
      'el primer sondeo llega antes del intervalo de régimen (calibración '
      'M14: las cinco descargas de punta a punta del owner contra un '
      'servidor real tardaron entre 4,7 s y 8,2 s, todas por debajo de los '
      '10 s de ADR-0009 §1)',
      () async {
        final _ManualAlbumPollScheduler scheduler = _ManualAlbumPollScheduler();
        final ProviderContainer container = _containerWith(
          getAlbumHandler: ({required baseUrl, required albumId}) async =>
              AlbumDetailSuccess(
                buildAlbumDetailResponse(availability: Availability.downloading),
              ),
          albumPollScheduler: scheduler.call,
        );
        addTearDown(container.dispose);
        await _signIn(container);

        final ServerCatalogController controller = container.read(
          serverCatalogControllerProvider.notifier,
        );
        controller.setAlbumPollingTarget('album-1');
        await controller.loadAlbum('album-1');

        expect(
          scheduler.delays.single,
          lessThan(kAlbumPollInterval),
          reason:
              'con un intervalo fijo de 10 s la descarga entera (4,7-8,2 s '
              'medidos) terminaba antes de que el sondeo preguntara ni una '
              'vez: la fila saltaba de "Queued" directa a su duración '
              'final sin pasar por "Downloading"',
        );
      },
    );

    test(
      'mientras la fila siga viva el sondeo se queda en 2 s fijos (D-222), no '
      'sube a 10 s; y la rampa 2-4-8 s ya no se usa',
      () async {
        final _ManualAlbumPollScheduler scheduler = _ManualAlbumPollScheduler();
        final ProviderContainer container = _containerWith(
          getAlbumHandler: ({required baseUrl, required albumId}) async =>
              AlbumDetailSuccess(
                buildAlbumDetailResponse(availability: Availability.downloading),
              ),
          albumPollScheduler: scheduler.call,
        );
        addTearDown(container.dispose);
        await _signIn(container);

        final ServerCatalogController controller = container.read(
          serverCatalogControllerProvider.notifier,
        );
        controller.setAlbumPollingTarget('album-1');
        await controller.loadAlbum('album-1');

        final List<Duration> observed = <Duration>[scheduler.delays.single];
        for (int i = 0; i < 5; i++) {
          await scheduler.fireOldest();
          observed.add(scheduler.delays.single);
        }

        expect(observed, everyElement(kLivePollInterval));
        expect(kLivePollInterval, const Duration(seconds: 2));
      },
    );

    test(
      'una fila sólo en cola (p. ej. diferida por el tope diario) se sondea '
      'despacio, no cada 2 s para siempre',
      () async {
        final _ManualAlbumPollScheduler scheduler = _ManualAlbumPollScheduler();
        final ProviderContainer container = _containerWith(
          getAlbumHandler: ({required baseUrl, required albumId}) async =>
              AlbumDetailSuccess(
                buildAlbumDetailResponse(availability: Availability.queued),
              ),
          albumPollScheduler: scheduler.call,
        );
        addTearDown(container.dispose);
        await _signIn(container);

        final ServerCatalogController controller = container.read(
          serverCatalogControllerProvider.notifier,
        );
        controller.setAlbumPollingTarget('album-1');
        await controller.loadAlbum('album-1');

        final List<Duration> observed = <Duration>[scheduler.delays.single];
        for (int i = 0; i < 5; i++) {
          await scheduler.fireOldest();
          observed.add(scheduler.delays.single);
        }

        expect(observed, everyElement(kAlbumPollInterval));
      },
    );

    test('sin nada vivo no se programa ningún sondeo (vuelve a la normalidad '
        'cuando la fila deja de estar viva)', () async {
      final _ManualAlbumPollScheduler scheduler = _ManualAlbumPollScheduler();
      int calls = 0;
      final ProviderContainer container = _containerWith(
        getAlbumHandler: ({required baseUrl, required albumId}) async {
          calls++;
          return AlbumDetailSuccess(
            buildAlbumDetailResponse(
              availability: calls == 1
                  ? Availability.downloading
                  : Availability.available,
            ),
          );
        },
        albumPollScheduler: scheduler.call,
      );
      addTearDown(container.dispose);
      await _signIn(container);

      final ServerCatalogController controller = container.read(
        serverCatalogControllerProvider.notifier,
      );
      controller.setAlbumPollingTarget('album-1');
      await controller.loadAlbum('album-1');
      expect(scheduler.delays, <Duration>[kLivePollInterval]);

      await scheduler.fireOldest();

      expect(calls, 2);
      expect(scheduler.pendingCount, 0);
    });

    test('el progreso que trae el sondeo llega a la fila (no se borra)', () async {
      final _ManualAlbumPollScheduler scheduler = _ManualAlbumPollScheduler();
      int calls = 0;
      final ProviderContainer container = _containerWith(
        getAlbumHandler: ({required baseUrl, required albumId}) async {
          calls++;
          return AlbumDetailSuccess(
            buildAlbumDetailResponse(
              availability: Availability.downloading,
              downloadProgress: calls == 1
                  ? null
                  : const DownloadProgress(percent: 0.5, totalBytes: 100),
            ),
          );
        },
        albumPollScheduler: scheduler.call,
      );
      addTearDown(container.dispose);
      await _signIn(container);

      final ServerCatalogController controller = container.read(
        serverCatalogControllerProvider.notifier,
      );
      controller.setAlbumPollingTarget('album-1');
      await controller.loadAlbum('album-1');
      expect(rowOf(container).downloadProgress, isNull);

      await scheduler.fireOldest();

      expect(rowOf(container).downloadProgress?.percent, 0.5);
    });

    test('con un lote activo y ninguna fila en marcha el sondeo sigue, pero '
        'a la cadencia lenta (Download all recién pulsado)', () async {
      final _ManualAlbumPollScheduler scheduler = _ManualAlbumPollScheduler();
      final ProviderContainer container = _containerWith(
        getAlbumHandler: ({required baseUrl, required albumId}) async =>
            AlbumDetailSuccess(
              buildAlbumDetailResponse(
                availability: Availability.notAvailable,
                activeBulk: const ActiveBulk(
                  id: 'bulk-1',
                  state: BulkState.inProgress,
                ),
              ),
            ),
        albumPollScheduler: scheduler.call,
      );
      addTearDown(container.dispose);
      await _signIn(container);

      final ServerCatalogController controller = container.read(
        serverCatalogControllerProvider.notifier,
      );
      controller.setAlbumPollingTarget('album-1');
      await controller.loadAlbum('album-1');
      for (int i = 0; i < 4; i++) {
        await scheduler.fireOldest();
      }

      expect(scheduler.delays.single, kAlbumPollInterval);
    });

    test('un fallo del sondeo sigue el backoff de error, no los 2 s', () async {
      final _ManualAlbumPollScheduler scheduler = _ManualAlbumPollScheduler();
      int calls = 0;
      final ProviderContainer container = _containerWith(
        getAlbumHandler: ({required baseUrl, required albumId}) async {
          calls++;
          return calls == 1
              ? AlbumDetailSuccess(
                  buildAlbumDetailResponse(availability: Availability.queued),
                )
              : const AlbumDetailFailure(CatalogErrorCode.network);
        },
        albumPollScheduler: scheduler.call,
      );
      addTearDown(container.dispose);
      await _signIn(container);

      final ServerCatalogController controller = container.read(
        serverCatalogControllerProvider.notifier,
      );
      controller.setAlbumPollingTarget('album-1');
      await controller.loadAlbum('album-1');
      await scheduler.fireOldest();

      expect(scheduler.delays.single, pollBackoffDelay(1));
      expect(scheduler.delays.single, greaterThan(kLivePollInterval));
    });
  });
}
