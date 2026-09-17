// Pruebas de `ImportController` (bloque B3b, `D-30`/`D-31`): flujo
// completo hasta el resumen, `downloadMissingTracks` activado por defecto
// y desmarcable, y la URL de demostración que lleva a
// `providerUnavailable` sin crear ninguna playlist.

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/domain/spotify_import.dart';
import 'package:melora_client/state/import_controller.dart';

/// Mismo patrón de planificador manual que `playback_controller_test.dart`.
class _ManualScheduler {
  void Function()? _pending;

  void schedule(Duration delay, void Function() onElapsed) {
    _pending = onElapsed;
  }

  void elapse() {
    final void Function()? callback = _pending;
    _pending = null;
    callback?.call();
  }
}

const String sampleUrl =
    'https://open.spotify.com/playlist/37i9dQZF1DX82Gpe9CVsdC';

void main() {
  late ProviderContainer container;
  late _ManualScheduler scheduler;

  setUp(() {
    scheduler = _ManualScheduler();
    container = ProviderContainer(
      overrides: [
        importSchedulerProvider.overrideWithValue(scheduler.schedule),
      ],
    );
    addTearDown(container.dispose);
  });

  ImportController controller() =>
      container.read(importControllerProvider.notifier);

  SpotifyImportState state() => container.read(importControllerProvider);

  test('downloadMissingTracks está activado por defecto', () {
    expect(state().downloadMissingTracks, isTrue);
  });

  test('downloadMissingTracks se puede desmarcar', () {
    controller().setDownloadMissingTracks(false);
    expect(state().downloadMissingTracks, isFalse);
  });

  test('flujo completo: submitUrl -> preview -> importing -> done', () {
    controller().submitUrl(sampleUrl);
    expect(state().phase, SpotifyImportPhase.fetching);

    scheduler.elapse();
    expect(state().phase, SpotifyImportPhase.preview);
    expect(state().preview, isNotNull);
    final int trackCount = state().preview!.trackCount;
    expect(trackCount, greaterThan(0));

    controller().confirmImport();
    expect(state().phase, SpotifyImportPhase.importing);
    expect(state().resolvedCount, 0);

    for (int i = 0; i < trackCount; i++) {
      scheduler.elapse();
    }

    expect(state().phase, SpotifyImportPhase.done);
    expect(state().resolvedCount, trackCount);
    expect(state().summary, isNotNull);
    expect(state().summary!.found, trackCount);
  });

  test('con downloadMissingTracks desmarcado, nada se marca como '
      'descargado en el resumen', () {
    controller().setDownloadMissingTracks(false);
    controller().submitUrl(sampleUrl);
    scheduler.elapse();

    final int trackCount = state().preview!.trackCount;
    controller().confirmImport();
    for (int i = 0; i < trackCount; i++) {
      scheduler.elapse();
    }

    expect(state().summary!.downloaded, 0);
  });

  test('la URL de proveedor caído lleva a providerUnavailable sin crear '
      'ninguna playlist', () {
    controller().submitUrl(providerUnavailableDemoUrl);

    expect(state().phase, SpotifyImportPhase.providerUnavailable);
    expect(state().preview, isNull);
    expect(state().summary, isNull);
    expect(state().errorMessage, isNotNull);
  });

  test('cancel a mitad de fetching invalida el tick ya planificado', () {
    controller().submitUrl(sampleUrl);
    expect(state().phase, SpotifyImportPhase.fetching);

    controller().cancel();
    expect(state().phase, SpotifyImportPhase.idle);

    // El callback de `_onFetched` sigue pendiente en el planificador
    // manual: al dispararlo, no debe revivir un flujo ya cancelado.
    scheduler.elapse();
    expect(state().phase, SpotifyImportPhase.idle);
    expect(state().preview, isNull);
  });

  test('reset limpia un flujo terminado (providerUnavailable) a idle', () {
    controller().submitUrl(providerUnavailableDemoUrl);
    expect(state().phase, SpotifyImportPhase.providerUnavailable);

    controller().reset();

    expect(state().phase, SpotifyImportPhase.idle);
    expect(state().errorMessage, isNull);
    expect(state().url, isEmpty);
  });
}
