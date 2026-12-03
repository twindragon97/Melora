// M30 idioma, tramo 20: pantalla de almacenamiento y bloque de copias de
// seguridad de la administración (ADR-0045).

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/ui/strings/app_catalog.dart';
import 'package:melora_client/ui/strings/app_strings.dart';
import 'package:melora_client/ui/strings/spanish.dart';

void main() {
  tearDown(() {
    AppCatalog.activate(AppLocale.english);
    AppCatalog.replaceSpanish(spanishTable);
  });

  test('almacenamiento y copias, en español', () {
    AppCatalog.activate(AppLocale.spanish);

    expect(AppStrings.storageDiskLabel, 'Disco');
    expect(AppStrings.storageLibraryLabel, 'Biblioteca');
    expect(AppStrings.storageTryAgain, 'Reintentar');
    expect(AppStrings.backupGroupLabel, 'Copias de seguridad');
    expect(AppStrings.backupNightlyOff, 'Desactivada');
    expect(AppStrings.backupNightlyOn(null, null), 'Activada');
    expect(
      AppStrings.backupNightlyOn(3, 'Europe/Madrid'),
      'Activada · 03:00 Europe/Madrid',
    );
    expect(AppStrings.backupRetained(1, null), '1 copia guardada');
    expect(AppStrings.backupRetained(4, null), '4 copias guardadas');
    expect(AppStrings.backupRetained(4, 7), '4 de 7 copias guardadas');
    expect(
      AppStrings.backupLastGood(const Duration(minutes: 5)),
      'Última copia hace 5 min',
    );
    expect(
      AppStrings.backupLastGood(Duration.zero),
      'Última copia ahora mismo',
    );
    expect(
      AppStrings.backupNotCountedTitle(3),
      '3 carpetas no cuentan como copias de seguridad',
    );
    expect(AppStrings.backupNotCountedMore(2), 'y 2 más');
    expect(
      AppStrings.backupNotCountedReason('future_name', 'x'),
      'tiene fecha futura',
    );
    expect(
      AppStrings.backupNotCountedReason('otro', 'x'),
      'motivo no reconocido: x',
    );
    expect(
      AppStrings.backupRefusedTooRecentWhen(null, 125),
      'Puedes volver a hacer una copia en 3 min.',
    );
    expect(
      AppStrings.backupStartUnknownDetail(418, 'teapot'),
      'El servidor respondió algo que esta app no conoce: HTTP 418 (teapot).',
    );
    expect(
      AppStrings.backupPassTechnicalDetail('boom'),
      'Detalle técnico: boom',
    );
  });

  test('el inglés sale idéntico en lo recompuesto', () {
    expect(AppStrings.backupNightlyOn(3, 'UTC'), 'On · 03:00 UTC');
    expect(AppStrings.backupRetained(4, 7), '4 of 7 backups kept');
    expect(AppStrings.backupRetained(1, null), '1 backup kept');
    expect(
      AppStrings.backupLastGood(const Duration(hours: 2)),
      'Last backup 2 h ago',
    );
    expect(
      AppStrings.backupNotCountedTitle(3),
      "3 folders don't count as backups",
    );
    expect(AppStrings.backupNotCountedMore(2), 'and 2 more');
    expect(
      AppStrings.backupRefusedTooRecentWhen(null, 125),
      'You can back up again in 3 min.',
    );
    expect(
      AppStrings.backupStartUnknownDetail(null, null),
      'The server answered something this app does not know: .',
    );
    expect(AppStrings.backupUnknownTitle('x'), 'Backup status: x');
    expect(
      AppStrings.backupNotCountedReason('zzz', 'q'),
      'unrecognised reason: q',
    );
  });
}
