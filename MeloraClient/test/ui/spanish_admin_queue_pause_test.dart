// M30 idioma, tramo 19: pausas, avisos y acciones de la cola de descargas del
// servidor (ADR-0045).

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/ui/strings/app_catalog.dart';
import 'package:melora_client/ui/strings/app_strings.dart';
import 'package:melora_client/ui/strings/spanish.dart';

void main() {
  tearDown(() {
    AppCatalog.activate(AppLocale.english);
    AppCatalog.replaceSpanish(spanishTable);
  });

  test('pausas y acciones de la cola, en español', () {
    AppCatalog.activate(AppLocale.spanish);

    expect(AppStrings.adminPauseConfirmAction, 'Pausar descargas');
    expect(AppStrings.adminMaxParallelJobs, 'Trabajos en paralelo');
    expect(AppStrings.adminRetryFailedJobs, 'Reintentar los fallidos');
    // Bajo un número: plural aprobado, no el estado de fila.
    expect(AppStrings.adminQueueFailedStat, 'Fallidas');
    expect(AppStrings.adminProvidersTitle, 'Proveedores');
    expect(
      AppStrings.adminStorageLead,
      'Uso de disco en la máquina que ejecuta Melora.',
    );
    expect(
      AppStrings.adminPauseQueueSubPausedAt('10:30'),
      'Afecta a todas las cuentas · en pausa desde las 10:30',
    );
    expect(
      AppStrings.adminAccountQueueEmptied('Marta'),
      'A Marta no le quedan descargas.',
    );
    expect(
      AppStrings.adminAccountJobMovedToNext('Thunderstruck'),
      'Thunderstruck pasa a ser la siguiente.',
    );
    expect(AppStrings.adminRetryableCount(1), '1 se puede reintentar');
    expect(AppStrings.adminRetryableCount(4), '4 se pueden reintentar');
    expect(
      AppStrings.adminRetryConfirmTitle(1),
      '¿Reintentar 1 descarga fallida?',
    );
    expect(
      AppStrings.adminRetryConfirmTitle(3),
      '¿Reintentar 3 descargas fallidas?',
    );
    expect(AppStrings.adminRetryConfirmAction(3), 'Reintentar 3');
    expect(
      AppStrings.adminRetryConfirmPermanent(1),
      '1 más ha fallado para siempre (por ejemplo, la pista no está '
      'disponible) y no se reintentará.',
    );
    expect(
      AppStrings.adminRetryConfirmPermanent(2),
      '2 más han fallado para siempre (por ejemplo, la pista no está '
      'disponible) y no se reintentarán.',
    );
    expect(
      AppStrings.adminParallelAnnouncement(3),
      'Trabajos en paralelo fijados en 3',
    );
    expect(
      AppStrings.adminQueueSlowedDown('14:00', null),
      'Frenada hasta las 14:00',
    );
    expect(
      AppStrings.adminQueueSlowedDown('14:00', 'Límite'),
      'Frenada hasta las 14:00 — Límite',
    );
    expect(
      AppStrings.adminQueueRecovering('X'),
      'Descargando de una en una durante un rato — X',
    );
    expect(
      AppStrings.adminQueueBrakeReason('bot_check'),
      'Comprobación anti-bots de YouTube',
    );
    expect(AppStrings.adminQueueBrakeReason('otro'), isNull);
  });

  test('lo recompuesto sale idéntico en inglés', () {
    expect(
      AppStrings.adminPauseQueueSubPausedAt('10:30'),
      'Affects every account · paused at 10:30',
    );
    expect(
      AppStrings.adminAccountQueueEmptied('Marta'),
      'Marta has no downloads left.',
    );
    expect(
      AppStrings.adminAccountQueueJobsChanged(1),
      '1 download appeared or moved to another group.',
    );
    expect(
      AppStrings.adminAccountQueueJobsChanged(3),
      '3 downloads appeared or moved to another group.',
    );
    expect(AppStrings.adminRetryableCount(1), '1 can be retried');
    expect(AppStrings.adminRetryableCount(4), '4 can be retried');
    expect(AppStrings.adminRetryConfirmTitle(1), 'Retry 1 failed download?');
    expect(AppStrings.adminRetryConfirmTitle(3), 'Retry 3 failed downloads?');
    expect(AppStrings.adminRetryAnnouncement(2), 'Retrying 2 failed downloads');
    expect(AppStrings.adminRetryConfirmAction(3), 'Retry 3');
    expect(
      AppStrings.adminRetryConfirmPermanent(2),
      "2 more failed for good (for example, the track isn't available) and "
      "won't be retried.",
    );
    expect(
      AppStrings.adminParallelAnnouncement(3),
      'Maximum parallel jobs set to 3',
    );
    expect(
      AppStrings.adminQueueSlowedDown('14:00', null),
      'Slowed down until 14:00',
    );
    expect(
      AppStrings.adminQueueSlowedDown('14:00', 'YouTube rate limit'),
      'Slowed down until 14:00 — YouTube rate limit',
    );
    expect(
      AppStrings.adminQueueRecovering(null),
      'Downloading one at a time for a while',
    );
    expect(
      AppStrings.adminQueueRecovering('X'),
      'Downloading one at a time for a while — X',
    );
  });
}
