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

/// Nunca dispara -- es el override por defecto de `albumPollSchedulerProvider`
/// en los tests que no ejercitan el sondeo. Sin esto, cualquier prueba que
/// deje una fila en `queued`/`downloading` (por ejemplo, el grupo de
/// `applyDownloadResult`) programaría un `Timer` real de 10 s
/// (`kAlbumPollInterval`) con el planificador de producción, que
/// sobreviviría al `container.dispose()` de la prueba.
void _noAlbumPolling(Duration delay, void Function() onElapsed) {}

ProviderContainer _containerWith({
  ListArtistsHandler? listArtistsHandler,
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
          listArtistsHandler: listArtistsHandler,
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

ArtistListResult _page(List<ArtistSummaryResponse> items, String? nextCursor) {
  return ArtistListSuccess(
    ArtistListResponse(items: items, nextCursor: nextCursor),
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
  group('loadArtists: estados distintos', () {
    test('éxito con ítems -> loaded, con el cursor de la página', () async {
      final ProviderContainer container = _containerWith(
        listArtistsHandler:
            ({required String baseUrl, int? limit, String? cursor}) async =>
                _page(<ArtistSummaryResponse>[
                  buildArtistSummary(id: 'a1', name: 'Artist One'),
                ], 'cursor-page-2'),
      );
      addTearDown(container.dispose);
      await _signIn(container);

      await container
          .read(serverCatalogControllerProvider.notifier)
          .loadArtists();

      final ServerCatalogState state = container.read(
        serverCatalogControllerProvider,
      );
      expect(state.artistListStatus, CatalogListStatus.loaded);
      expect(state.artists.map((a) => a.id), <String>['a1']);
      expect(state.artistListCursor, 'cursor-page-2');
      expect(state.artistListError, isNull);
    });

    test('cero ítems -> empty, no error', () async {
      final ProviderContainer container = _containerWith(
        listArtistsHandler:
            ({required String baseUrl, int? limit, String? cursor}) async =>
                _page(const <ArtistSummaryResponse>[], null),
      );
      addTearDown(container.dispose);
      await _signIn(container);

      await container
          .read(serverCatalogControllerProvider.notifier)
          .loadArtists();

      expect(
        container.read(serverCatalogControllerProvider).artistListStatus,
        CatalogListStatus.empty,
      );
    });

    test('503 unavailable -> error, con el código expuesto', () async {
      final ProviderContainer container = _containerWith(
        listArtistsHandler:
            ({required String baseUrl, int? limit, String? cursor}) async =>
                const ArtistListFailure(CatalogErrorCode.unavailable),
      );
      addTearDown(container.dispose);
      await _signIn(container);

      await container
          .read(serverCatalogControllerProvider.notifier)
          .loadArtists();

      final ServerCatalogState state = container.read(
        serverCatalogControllerProvider,
      );
      expect(state.artistListStatus, CatalogListStatus.error);
      expect(state.artistListError, CatalogErrorCode.unavailable);
    });
  });

  group('loadMoreArtists: paginación', () {
    test('dos páginas se añaden en orden, sin duplicados', () async {
      int calls = 0;
      final ProviderContainer container = _containerWith(
        listArtistsHandler:
            ({required String baseUrl, int? limit, String? cursor}) async {
              calls++;
              if (cursor == null) {
                return _page(<ArtistSummaryResponse>[
                  buildArtistSummary(id: 'a1', name: 'Artist One'),
                  buildArtistSummary(id: 'a2', name: 'Artist Two'),
                ], 'cursor-2');
              }
              expect(cursor, 'cursor-2');
              // El servidor repite `a2` entre páginas (empate en el orden, o un
              // reintento): no debe duplicarse en el estado.
              return _page(<ArtistSummaryResponse>[
                buildArtistSummary(id: 'a2', name: 'Artist Two'),
                buildArtistSummary(id: 'a3', name: 'Artist Three'),
              ], null);
            },
      );
      addTearDown(container.dispose);
      await _signIn(container);

      final ServerCatalogController controller = container.read(
        serverCatalogControllerProvider.notifier,
      );
      await controller.loadArtists();
      await controller.loadMoreArtists();

      final ServerCatalogState state = container.read(
        serverCatalogControllerProvider,
      );
      expect(calls, 2);
      expect(state.artists.map((a) => a.id), <String>['a1', 'a2', 'a3']);
      // `next_cursor: null` termina la paginación.
      expect(state.artistListCursor, isNull);
      expect(state.isLoadingMoreArtists, isFalse);
    });

    test('página fallida conserva lo ya cargado y expone el error', () async {
      final ProviderContainer container = _containerWith(
        listArtistsHandler:
            ({required String baseUrl, int? limit, String? cursor}) async {
              if (cursor == null) {
                return _page(<ArtistSummaryResponse>[
                  buildArtistSummary(id: 'a1', name: 'Artist One'),
                ], 'cursor-2');
              }
              return const ArtistListFailure(CatalogErrorCode.network);
            },
      );
      addTearDown(container.dispose);
      await _signIn(container);

      final ServerCatalogController controller = container.read(
        serverCatalogControllerProvider.notifier,
      );
      await controller.loadArtists();
      await controller.loadMoreArtists();

      final ServerCatalogState state = container.read(
        serverCatalogControllerProvider,
      );
      expect(state.artists.map((a) => a.id), <String>['a1']);
      expect(state.artistListStatus, CatalogListStatus.loaded);
      expect(state.artistListError, CatalogErrorCode.network);
      expect(state.isLoadingMoreArtists, isFalse);
    });
  });

  group('cierre de sesión', () {
    test('signOut vacía el catálogo del servidor cargado', () async {
      final ProviderContainer container = _containerWith(
        listArtistsHandler:
            ({required String baseUrl, int? limit, String? cursor}) async =>
                _page(<ArtistSummaryResponse>[
                  buildArtistSummary(id: 'a1', name: 'Artist One'),
                ], null),
      );
      addTearDown(container.dispose);
      await _signIn(container);

      final ServerCatalogController controller = container.read(
        serverCatalogControllerProvider.notifier,
      );
      await controller.loadArtists();
      expect(
        container.read(serverCatalogControllerProvider).artistListStatus,
        CatalogListStatus.loaded,
      );

      await container.read(sessionControllerProvider.notifier).signOut();

      final ServerCatalogState state = container.read(
        serverCatalogControllerProvider,
      );
      expect(state, const ServerCatalogState.initial());
      expect(state.artists, isEmpty);
      expect(state.artistListStatus, CatalogListStatus.idle);
    });
  });

  group('refresco (M6-E, encontrado por el owner el 2026-09-30)', () {
    test('una segunda carga refleja que el catálogo se ha vaciado', () async {
      // El fallo exacto: el owner retiró la semilla del servidor, volvió a
      // entrar en Catálogo y seguía viendo los cuatro artistas. La lista se
      // pedía una sola vez por arranque, así que no había forma de ver un
      // catálogo que había cambiado sin cerrar y abrir la app.
      int llamadas = 0;
      final ProviderContainer container = _containerWith(
        listArtistsHandler: ({required baseUrl, limit, cursor}) async {
          llamadas += 1;
          if (llamadas == 1) {
            return ArtistListSuccess(
              ArtistListResponse(
                items: <ArtistSummaryResponse>[buildArtistSummary()],
                nextCursor: null,
              ),
            );
          }
          return const ArtistListSuccess(
            ArtistListResponse(
              items: <ArtistSummaryResponse>[],
              nextCursor: null,
            ),
          );
        },
      );
      addTearDown(container.dispose);
      await _signIn(container);

      final ServerCatalogController controller = container.read(
        serverCatalogControllerProvider.notifier,
      );

      await controller.loadArtists();
      expect(
        container.read(serverCatalogControllerProvider).artistListStatus,
        CatalogListStatus.loaded,
      );

      await controller.loadArtists();

      expect(
        container.read(serverCatalogControllerProvider).artistListStatus,
        CatalogListStatus.empty,
        reason: 'el catálogo retirado tiene que verse como vacío, no cacheado',
      );
      expect(container.read(serverCatalogControllerProvider).artists, isEmpty);
    });

    test('refrescar con datos ya cargados no vuelve a `loading`', () async {
      // Sin esto, entrar y salir de Catálogo parpadearía con el esqueleto de
      // carga cada vez. La lista solo se vacía cuando de verdad no hay nada.
      final ProviderContainer container = _containerWith(
        listArtistsHandler: ({required baseUrl, limit, cursor}) async =>
            ArtistListSuccess(
              ArtistListResponse(
                items: <ArtistSummaryResponse>[buildArtistSummary()],
                nextCursor: null,
              ),
            ),
      );
      addTearDown(container.dispose);
      await _signIn(container);

      final ServerCatalogController controller = container.read(
        serverCatalogControllerProvider.notifier,
      );
      await controller.loadArtists();

      final List<CatalogListStatus> vistos = <CatalogListStatus>[];
      container.listen(serverCatalogControllerProvider, (previous, next) {
        vistos.add(next.artistListStatus);
      });

      await controller.loadArtists();

      expect(
        vistos,
        isNot(contains(CatalogListStatus.loading)),
        reason: 'con artistas en pantalla, refrescar no enseña el esqueleto',
      );
    });

    test(
      'si el refresco falla, se dice; no se enseña la copia anterior',
      () async {
        // M6-F depende de esto: con el servidor parado, volver a entrar tiene
        // que decir que no está disponible. Enseñar en silencio una copia que no
        // se ha podido confirmar sería peor que el error.
        int llamadas = 0;
        final ProviderContainer container = _containerWith(
          listArtistsHandler: ({required baseUrl, limit, cursor}) async {
            llamadas += 1;
            if (llamadas == 1) {
              return ArtistListSuccess(
                ArtistListResponse(
                  items: <ArtistSummaryResponse>[buildArtistSummary()],
                  nextCursor: null,
                ),
              );
            }
            return const ArtistListFailure(CatalogErrorCode.unavailable);
          },
        );
        addTearDown(container.dispose);
        await _signIn(container);

        final ServerCatalogController controller = container.read(
          serverCatalogControllerProvider.notifier,
        );
        await controller.loadArtists();
        await controller.loadArtists();

        final ServerCatalogState state = container.read(
          serverCatalogControllerProvider,
        );
        expect(state.artistListStatus, CatalogListStatus.error);
        expect(state.artistListError, CatalogErrorCode.unavailable);
      },
    );
  });

  group('aviso de recomprobación (owner, 2026-09-30)', () {
    test(
      'refrescar con artistas en pantalla marca isRefreshingArtists',
      () async {
        // Con la API parada, el owner vio los cuatro artistas un par de segundos
        // y luego el error, y preguntó si debía ser así. No: conservar lo
        // anterior evita el parpadeo, pero sin avisar lo presenta como
        // confirmado. La bandera es lo que deja a la pantalla decir la verdad.
        final ProviderContainer container = _containerWith(
          listArtistsHandler: ({required baseUrl, limit, cursor}) async =>
              ArtistListSuccess(
                ArtistListResponse(
                  items: <ArtistSummaryResponse>[buildArtistSummary()],
                  nextCursor: null,
                ),
              ),
        );
        addTearDown(container.dispose);
        await _signIn(container);

        final ServerCatalogController controller = container.read(
          serverCatalogControllerProvider.notifier,
        );
        await controller.loadArtists();
        expect(
          container.read(serverCatalogControllerProvider).isRefreshingArtists,
          isFalse,
        );

        final List<bool> vistos = <bool>[];
        container.listen(serverCatalogControllerProvider, (previous, next) {
          vistos.add(next.isRefreshingArtists);
        });

        await controller.loadArtists();

        expect(vistos, contains(true), reason: 'tiene que anunciarse en vuelo');
        expect(
          container.read(serverCatalogControllerProvider).isRefreshingArtists,
          isFalse,
          reason: 'y apagarse al terminar',
        );
      },
    );

    test('la primera carga no se marca como recomprobación', () async {
      // Sin artistas en pantalla no hay nada que presentar como confirmado:
      // ahí el estado correcto es `loading`, no "comprobando".
      final ProviderContainer container = _containerWith(
        listArtistsHandler: ({required baseUrl, limit, cursor}) async =>
            ArtistListSuccess(
              ArtistListResponse(
                items: <ArtistSummaryResponse>[buildArtistSummary()],
                nextCursor: null,
              ),
            ),
      );
      addTearDown(container.dispose);
      await _signIn(container);

      final List<bool> vistos = <bool>[];
      container.listen(serverCatalogControllerProvider, (previous, next) {
        vistos.add(next.isRefreshingArtists);
      });

      await container
          .read(serverCatalogControllerProvider.notifier)
          .loadArtists();

      expect(vistos, isNot(contains(true)));
    });

    test('un refresco fallido apaga el aviso', () async {
      int llamadas = 0;
      final ProviderContainer container = _containerWith(
        listArtistsHandler: ({required baseUrl, limit, cursor}) async {
          llamadas += 1;
          if (llamadas == 1) {
            return ArtistListSuccess(
              ArtistListResponse(
                items: <ArtistSummaryResponse>[buildArtistSummary()],
                nextCursor: null,
              ),
            );
          }
          return const ArtistListFailure(CatalogErrorCode.unavailable);
        },
      );
      addTearDown(container.dispose);
      await _signIn(container);

      final ServerCatalogController controller = container.read(
        serverCatalogControllerProvider.notifier,
      );
      await controller.loadArtists();
      await controller.loadArtists();

      final ServerCatalogState state = container.read(
        serverCatalogControllerProvider,
      );
      expect(state.artistListStatus, CatalogListStatus.error);
      expect(
        state.isRefreshingArtists,
        isFalse,
        reason: 'un aviso de "comprobando" que no se apaga es peor que ninguno',
      );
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
        reason: 'like/unlike no tiene endpoint real todavía',
      );
      expect(
        row.availableActions,
        isNot(contains(TrackAction.unlike)),
        reason: 'like/unlike no tiene endpoint real todavía',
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
                  ? Availability.queued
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
      expect(rowOf(container).availability, Availability.queued);
      expect(
        scheduler.delays,
        <Duration>[kAlbumPollRampUp.first],
        reason:
            'ADR-0009 §1 + calibración M14: el primer sondeo usa el '
            'escalón rápido de la rampa, no el tope de 10 s directamente',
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
      'la cadencia sube por la rampa hasta el tope de 10 s y se queda ahí '
      '-- no sigue rápida para siempre (un álbum largo, p. ej. "The '
      'Scarecrow" de ~11 min, no puede recibir un sondeo cada 2 s todo el '
      'tiempo)',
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
        for (int i = 0; i < kAlbumPollRampUp.length + 1; i++) {
          await scheduler.fireOldest();
          observed.add(scheduler.delays.single);
        }

        expect(
          observed,
          <Duration>[...kAlbumPollRampUp, kAlbumPollInterval, kAlbumPollInterval],
          reason:
              'agotada la rampa, converge al tope de ADR-0009 §1 (10 s) y '
              'se queda ahí -- dos ticks seguidos en el tope, no uno solo, '
              'para que una rampa que solo llegara a 10 s una vez y '
              'volviera a bajar también falle aquí',
        );
      },
    );
  });
}
