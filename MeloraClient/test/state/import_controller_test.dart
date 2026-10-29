// Pruebas de `ImportController` (M20 C3, `m20-spotify-import.md` §1.2-§1.4):
// vista previa, creación, sondeo acotado y «Continue in background», todo
// contra un repositorio falso.

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/realtime_channel.dart';
import 'package:melora_client/data/api/realtime_events.dart';
import 'package:melora_client/data/api/spotify_imports_repository.dart' as api;
import 'package:melora_client/domain/spotify_import.dart';
import 'package:melora_client/state/import_controller.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/state/import_sync.dart';
import 'package:melora_client/state/library_saves_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/state/session_controller.dart';

import '../support/fake_signed_in_session.dart';
import '../support/fake_spotify_imports_repository.dart';

const String _playlistUrl =
    'https://open.spotify.com/playlist/37i9dQZF1DX4UtSsGT1Sbe';
const String _trackUrl =
    'https://open.spotify.com/track/37i9dQZF1DX4UtSsGT1Sbe';
const String _albumUrl =
    'https://open.spotify.com/album/37i9dQZF1DX4UtSsGT1Sbe';

/// Guardado que contesta cuando la prueba lo decide.
class _ManualSaves extends LibrarySavesController {
  @override
  LibrarySavesState build() => const LibrarySavesState();

  @override
  Future<LibrarySavesErrorCode?> saveExternalAlbum(String browseId) =>
      savesReply.future;
}

Completer<LibrarySavesErrorCode?> savesReply =
    Completer<LibrarySavesErrorCode?>();

/// Canal sin conexión: el respaldo de `ImportSync` es lo único que sigue.
class _StoppedChannelController extends RealtimeChannelController {
  @override
  Stream<RealtimeEvent> get events => const Stream<RealtimeEvent>.empty();

  @override
  RealtimeConnectionState build() => const RealtimeStopped();
}

/// Planificador manual: guarda lo pendiente y lo ejecuta cuando se le pide.
class _ManualScheduler {
  final List<void Function()> pending = <void Function()>[];

  void schedule(Duration delay, void Function() onElapsed) {
    pending.add(onElapsed);
  }

  Future<void> elapse() async {
    final List<void Function()> due = List<void Function()>.of(pending);
    pending.clear();
    for (final void Function() callback in due) {
      callback();
    }
    await Future<void>.delayed(Duration.zero);
  }
}

void main() {
  late ProviderContainer container;
  late FakeSpotifyImportsRepository repository;
  late _ManualScheduler scheduler;

  setUp(() {
    FakeSignedInSession.userId = 'user-a';
    savesReply = Completer<LibrarySavesErrorCode?>();
    repository = FakeSpotifyImportsRepository();
    scheduler = _ManualScheduler();
    container = ProviderContainer(
      overrides: [
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        librarySavesControllerProvider.overrideWith(_ManualSaves.new),
        realtimeChannelControllerProvider.overrideWith(
          _StoppedChannelController.new,
        ),
        api.spotifyImportsRepositoryProvider.overrideWithValue(repository),
        importSchedulerProvider.overrideWithValue(scheduler.schedule),
      ],
    );
    addTearDown(container.dispose);
    repository.onPreview = (_) async =>
        api.SpotifyImportSuccess(samplePreview());
    repository.onCreate =
        ({required url, required download, required allowDuplicate}) async =>
            api.SpotifyImportSuccess(sampleJob());
  });

  ImportController controller() =>
      container.read(importControllerProvider.notifier);
  SpotifyImportState state() => container.read(importControllerProvider);

  test('una cadena que no es un enlace no arranca nada', () async {
    await controller().start('hola');
    expect(state().phase, SpotifyImportPhase.idle);
    expect(repository.calls, isEmpty);
  });

  test('un enlace de álbum va a linkAlbum, no a la vista previa', () async {
    repository.onLinkAlbum = (_) async =>
        const api.SpotifyImportSuccess<api.SpotifyAlbumLinkOutcome>(
          api.SpotifyAlbumSaved('ytm:MPREb_x'),
        );
    await controller().start(_albumUrl);
    expect(state().phase, SpotifyImportPhase.albumSaved);
    expect(state().albumRef, 'ytm:MPREb_x');
    expect(repository.calls, <String>['linkAlbum']);
  });

  test('wrong_kind de una canción sigue el flujo de canción', () async {
    repository.onPreview = (_) async => const api.SpotifyImportFailureResult(
      api.SpotifyImportErrorCode.wrongKind,
      wrongKind: 'track',
    );
    repository.onLinkTrack = (_) async =>
        const api.SpotifyImportFailureResult<api.SpotifyTrackLinkOutcome>(
          api.SpotifyImportErrorCode.trackNotFound,
        );
    await controller().start(_playlistUrl);
    expect(state().phase, SpotifyImportPhase.failed);
    expect(state().errorCode, api.SpotifyImportErrorCode.trackNotFound);
    expect(repository.calls, <String>['preview', 'linkTrack']);
  });

  test(
    'vista previa: descarga activa si hay permiso, bloqueada si no',
    () async {
      await controller().start(_playlistUrl);
      expect(state().phase, SpotifyImportPhase.preview);
      expect(state().download, isTrue);

      repository.onPreview = (_) async =>
          api.SpotifyImportSuccess(samplePreview(canDownload: false));
      await controller().start(_playlistUrl);
      expect(state().download, isFalse);
      controller().setDownload(true);
      expect(
        state().download,
        isFalse,
        reason: 'sin permiso no se puede activar',
      );
      await controller().confirm();
      expect(repository.lastDownload, isFalse);
    },
  );

  test('error de la vista previa: failed con su código', () async {
    repository.onPreview = (_) async => const api.SpotifyImportFailureResult(
      api.SpotifyImportErrorCode.notFound,
    );
    await controller().start(_playlistUrl);
    expect(state().phase, SpotifyImportPhase.failed);
    expect(state().errorCode, api.SpotifyImportErrorCode.notFound);
  });

  test('confirmar pasa a starting al instante y luego a importing', () async {
    await controller().start(_playlistUrl);
    final Future<void> pending = controller().confirm();
    expect(state().phase, SpotifyImportPhase.starting);
    await pending;
    expect(state().phase, SpotifyImportPhase.importing);
    expect(state().activeImportId, 'imp-1');
    expect(scheduler.pending, hasLength(1), reason: 'un solo sondeo activo');
  });

  test('el POST fallido vuelve a la vista previa con el error', () async {
    await controller().start(_playlistUrl);
    repository.onCreate =
        ({required url, required download, required allowDuplicate}) async =>
            const api.SpotifyImportFailureResult(
              api.SpotifyImportErrorCode.tooManyActive,
            );
    await controller().confirm();
    expect(state().phase, SpotifyImportPhase.preview);
    expect(state().errorCode, api.SpotifyImportErrorCode.tooManyActive);
    expect(state().preview, isNotNull);
  });

  test('409: vuelve a la vista previa con las copias existentes', () async {
    await controller().start(_playlistUrl);
    repository.onCreate =
        ({required url, required download, required allowDuplicate}) async =>
            api.SpotifyImportFailureResult(
              api.SpotifyImportErrorCode.alreadyImported,
              alreadyImported: <api.AlreadyImportedPlaylist>[
                api.AlreadyImportedPlaylist(
                  playlistId: 'p1',
                  name: 'All Out 80s',
                  importedAt: DateTime.utc(2026, 10, 1),
                ),
              ],
            );
    await controller().confirm();
    expect(state().phase, SpotifyImportPhase.preview);
    expect(state().alreadyImported.single.playlistId, 'p1');

    await controller().confirm(allowDuplicate: true);
    expect(repository.lastAllowDuplicate, isTrue);
  });

  test('el sondeo sigue hasta terminar y entonces se para', () async {
    await controller().start(_playlistUrl);
    await controller().confirm();

    repository.onGet = (_) async => api.SpotifyImportSuccess(
      sampleJob(
        state: api.SpotifyImportState.resolving,
        counts: const api.SpotifyImportCounts(total: 150, matched: 45),
      ),
    );
    await scheduler.elapse();
    expect(state().phase, SpotifyImportPhase.importing);
    expect(state().job!.counts.matched, 45);
    expect(scheduler.pending, hasLength(1));

    repository.onGet = (_) async => api.SpotifyImportSuccess(
      sampleJob(state: api.SpotifyImportState.finished, playlistId: 'p9'),
    );
    await scheduler.elapse();
    expect(state().phase, SpotifyImportPhase.done);
    expect(scheduler.pending, isEmpty, reason: 'terminado: sin más sondeos');
  });

  test('importación fallida: failed con su failure_class', () async {
    await controller().start(_playlistUrl);
    await controller().confirm();
    repository.onGet = (_) async => api.SpotifyImportSuccess(
      sampleJob(
        state: api.SpotifyImportState.failed,
        failure: api.SpotifyImportFailure.incomplete,
      ),
    );
    await scheduler.elapse();
    expect(state().phase, SpotifyImportPhase.failed);
    expect(state().failure, api.SpotifyImportFailure.incomplete);
    expect(scheduler.pending, isEmpty);
  });

  test('sondeo acotado: tras $importMaxPollFailures fallos se rinde', () async {
    await controller().start(_playlistUrl);
    await controller().confirm();
    repository.onGet = (_) async => const api.SpotifyImportFailureResult(
      api.SpotifyImportErrorCode.network,
    );
    for (int i = 0; i < importMaxPollFailures; i++) {
      await scheduler.elapse();
    }
    expect(state().isConnectionLost, isTrue);
    expect(scheduler.pending, isEmpty, reason: 'ya no sondea solo');
    expect(state().phase, SpotifyImportPhase.importing);

    repository.onGet = (_) async => api.SpotifyImportSuccess(sampleJob());
    controller().refresh();
    await Future<void>.delayed(Duration.zero);
    expect(state().isConnectionLost, isFalse);
    expect(scheduler.pending, hasLength(1));
  });

  test(
    '«Continue in background» conserva el id y suelta el sondeo del controlador',
    () async {
      await controller().start(_playlistUrl);
      await controller().confirm();

      controller().continueInBackground();
      expect(state().phase, SpotifyImportPhase.idle);
      expect(state().activeImportId, 'imp-1');
      // Deja que ImportSync (que nace aquí) termine su recuperación inicial.
      await Future<void>.delayed(Duration.zero);

      final int getsBefore = repository.calls.where((c) => c == 'get').length;
      scheduler.pending.clear();
      await Future<void>.delayed(Duration.zero);
      expect(
        repository.calls.where((c) => c == 'get').length,
        getsBefore,
        reason: 'la cadena del controlador no vuelve a leer',
      );
    },
  );

  test(
    '«Continue in background» sin canal deja la importación en active y sondea',
    () async {
      await controller().start(_playlistUrl);
      await controller().confirm();
      final ProviderSubscription<ImportSyncState> keepAlive = container.listen(
        importSyncProvider,
        (_, _) {},
      );
      addTearDown(keepAlive.close);
      await Future<void>.delayed(Duration.zero);
      scheduler.pending.clear();

      controller().continueInBackground();
      expect(container.read(importSyncProvider).active, contains('imp-1'));
      expect(scheduler.pending, hasLength(1), reason: 'respaldo planificado');

      final int getsBefore = repository.calls.where((c) => c == 'get').length;
      await scheduler.elapse();
      expect(
        repository.calls.where((c) => c == 'get').length,
        getsBefore + 1,
        reason: 'sin canal el respaldo relee',
      );
    },
  );

  test('refresh() dos veces deja una sola cadena de sondeo', () async {
    await controller().start(_playlistUrl);
    await controller().confirm();
    repository.onGet = (_) async => api.SpotifyImportSuccess(sampleJob());
    scheduler.pending.clear();

    controller().refresh();
    controller().refresh();
    await Future<void>.delayed(Duration.zero);
    expect(scheduler.pending, hasLength(1));
  });

  test('cancelar la vista previa limpia el flujo', () async {
    await controller().start(_playlistUrl);
    controller().cancel();
    expect(state().phase, SpotifyImportPhase.idle);
    expect(state().preview, isNull);
  });

  test('una vista previa que llega tras cancelar se ignora', () async {
    repository.onPreview = (_) async {
      await Future<void>.delayed(const Duration(milliseconds: 5));
      return api.SpotifyImportSuccess(samplePreview());
    };
    final Future<void> pending = controller().start(_playlistUrl);
    controller().cancel();
    await pending;
    expect(state().phase, SpotifyImportPhase.idle);
  });

  group('aislamiento entre sesiones (CF6)', () {
    void switchToUserB() {
      (container.read(sessionControllerProvider.notifier)
              as FakeSignedInSession)
          .signInAs('user-b');
      container.invalidate(importControllerProvider);
      // La pantalla escucha el proveedor: se reconstruye en el acto.
      container.read(importControllerProvider);
    }

    test('linkAlbum en vuelo: otro usuario no hereda el resultado', () async {
      final Completer<api.SpotifyImportResult<api.SpotifyAlbumLinkOutcome>>
      reply = Completer<api.SpotifyImportResult<api.SpotifyAlbumLinkOutcome>>();
      repository.onLinkAlbum = (_) => reply.future;
      final Future<void> pending = controller().start(_albumUrl);
      await pumpEventQueue();
      switchToUserB();
      reply.complete(
        const api.SpotifyImportSuccess<api.SpotifyAlbumLinkOutcome>(
          api.SpotifyAlbumSaved('ytm:MPREb_x'),
        ),
      );
      await pending;
      expect(state().phase, SpotifyImportPhase.idle);
      expect(state().albumRef, isNull);
      expect(container.read(toastControllerProvider).message, isNull);
    });

    test('linkTrack en vuelo: otro usuario no hereda la hoja', () async {
      final Completer<api.SpotifyImportResult<api.SpotifyTrackLinkOutcome>>
      reply = Completer<api.SpotifyImportResult<api.SpotifyTrackLinkOutcome>>();
      repository.onLinkTrack = (_) => reply.future;
      final Future<void> pending = controller().start(_trackUrl);
      await pumpEventQueue();
      switchToUserB();
      reply.complete(
        const api.SpotifyImportSuccess<api.SpotifyTrackLinkOutcome>(
          api.SpotifyTrackPick('res-1'),
        ),
      );
      await pending;
      expect(state().phase, SpotifyImportPhase.idle);
      expect(state().pickResolutionId, isNull);
    });

    test('chooseAlbum: un guardado descartado no es éxito', () async {
      repository.onLinkAlbum = (_) async =>
          const api.SpotifyImportSuccess<api.SpotifyAlbumLinkOutcome>(
            api.SpotifyAlbumChoose(<api.SpotifyAlbumCandidate>[
              api.SpotifyAlbumCandidate(
                browseId: 'MPREb_x',
                title: 'T',
                artists: <String>['A'],
              ),
            ]),
          );
      await controller().start(_albumUrl);
      expect(state().phase, SpotifyImportPhase.chooseAlbum);
      final Future<void> pending = controller().chooseAlbum(
        state().albumCandidates.single,
      );
      await pumpEventQueue();
      switchToUserB();
      savesReply.complete(null);
      await pending;
      expect(state().phase, SpotifyImportPhase.idle);
      expect(container.read(toastControllerProvider).message, isNull);
    });

    test('chooseAlbum: null en la misma sesión no es éxito ni avisa', () async {
      repository.onLinkAlbum = (_) async =>
          const api.SpotifyImportSuccess<api.SpotifyAlbumLinkOutcome>(
            api.SpotifyAlbumChoose(<api.SpotifyAlbumCandidate>[
              api.SpotifyAlbumCandidate(
                browseId: 'MPREb_x',
                title: 'T',
                artists: <String>['A'],
              ),
            ]),
          );
      await controller().start(_albumUrl);
      final Future<void> pending = controller().chooseAlbum(
        state().albumCandidates.single,
      );
      await pumpEventQueue();
      savesReply.complete(null);
      await pending;
      expect(state().phase, SpotifyImportPhase.chooseAlbum);
      expect(state().savingBrowseId, isNull);
      expect(container.read(toastControllerProvider).message, isNull);
    });
  });
}
