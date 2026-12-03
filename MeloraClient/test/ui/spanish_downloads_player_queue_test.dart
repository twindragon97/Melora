// M30 idioma, tramo 6: Descargas, Elige una versión, Reproductor y Cola
// (ADR-0045).

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/downloads_responses.dart';
import 'package:melora_client/data/api/matching_responses.dart' show MatchBand;
import 'package:melora_client/ui/strings/app_catalog.dart';
import 'package:melora_client/ui/strings/app_strings.dart';
import 'package:melora_client/ui/strings/spanish.dart';

void main() {
  tearDown(() {
    AppCatalog.activate(AppLocale.english);
    AppCatalog.replaceSpanish(spanishTable);
  });

  test('con el español activo, las cuatro secciones devuelven español', () {
    AppCatalog.activate(AppLocale.spanish);

    expect(AppStrings.downloadsTitle, 'Descargas');
    expect(AppStrings.pauseAll, 'Pausar todo');
    expect(AppStrings.downloadsFindMusic, 'Buscar música');
    expect(
      AppStrings.downloadQueueWaitLabel(DownloadQueueWait.pausedByYou),
      'Pausaste las descargas',
    );
    expect(AppStrings.needsPickTitle, 'Elige una versión');
    expect(AppStrings.needsPickCancel, 'Cancelar');
    expect(
      AppStrings.needsPickDegradations(<String>[
        'duration_unknown',
        'artist_unverified',
      ]),
      'no se sabe cuánto dura · no se pudo verificar el artista',
    );
    expect(AppStrings.playerQueue, 'Cola');
    expect(AppStrings.playerNowPlaying, 'Ahora suena');
    expect(AppStrings.queueNextUp, 'A continuación');
    expect(AppStrings.queueClear, 'Vaciar');
    expect(AppStrings.queueRemove, 'Quitar');
  });

  test('las funciones con marcador se rellenan en español', () {
    AppCatalog.activate(AppLocale.spanish);

    expect(
      AppStrings.needsPickConfidenceLabel(MatchBand.high),
      'Coincidencia alta',
    );
    expect(
      AppStrings.needsPickExplanation('Thunderstruck'),
      'Melora encontró varias versiones de «Thunderstruck» y no está lo '
      'bastante segura para elegir una. Elige la correcta.',
    );
    expect(
      AppStrings.needsPickDiscardedToggle(1, expanded: false),
      'Mostrar 1 versión rechazada',
    );
    expect(
      AppStrings.needsPickDiscardedToggle(3, expanded: true),
      'Ocultar 3 versiones rechazadas',
    );
    expect(AppStrings.queueMeta(3, 'Rock Classics'), '3 · Rock Classics');
    expect(AppStrings.queueMeta(3, null), '3');
    // El decimal de los kHz sigue con punto en los dos idiomas (clase abierta,
    // plan §6.4): sólo se traduce el texto.
    expect(
      AppStrings.playerFormatInfoLine(
        codec: 'mp3',
        bitrateKbps: 320,
        sampleRateHz: 44100,
        channels: 2,
        container: 'mp3',
      ),
      'MP3 · 320 kbps · 44.1 kHz · Estéreo · MP3',
    );
    expect(
      AppStrings.playerFormatInfoLine(
        codec: 'flac',
        bitrateKbps: 900,
        sampleRateHz: 48000,
        channels: 6,
        container: 'flac',
      ),
      'FLAC · 900 kbps · 48.0 kHz · 6 can. · FLAC',
    );
  });

  test('en inglés el texto que ya se veía no cambia', () {
    expect(AppStrings.downloadsTitle, 'Downloads');
    expect(AppStrings.playerQueue, 'Queue');
    expect(
      AppStrings.queueNothingNextSub,
      'Use Add to queue on any song to line it up here.',
    );
    expect(AppStrings.needsPickConfidenceLabel(MatchBand.low), 'Low match');
    expect(
      AppStrings.needsPickExplanation('Thunderstruck'),
      'Melora found several versions of “Thunderstruck” and is not '
      'confident enough to pick one. Choose the right one.',
    );
    expect(
      AppStrings.needsPickDiscardedToggle(1, expanded: true),
      'Hide 1 rejected version',
    );
    expect(
      AppStrings.needsPickDiscardedToggle(2, expanded: false),
      'Show 2 rejected versions',
    );
    expect(AppStrings.queueMeta(3, 'Rock Classics'), '3 · Rock Classics');
    expect(
      AppStrings.playerFormatInfoLine(
        codec: 'mp3',
        bitrateKbps: 320,
        sampleRateHz: 44100,
        channels: 6,
        container: 'mp3',
      ),
      'MP3 · 320 kbps · 44.1 kHz · 6 ch · MP3',
    );
  });
}
