// M30 tramo 2: la tabla española de la estructura compartida (disponibilidad,
// acciones, primitivas, navegación). La clave es el inglés (ADR-0045).

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/ui/strings/app_catalog.dart';
import 'package:melora_client/ui/strings/app_strings.dart';
import 'package:melora_client/ui/strings/spanish.dart';

void main() {
  tearDown(() {
    AppCatalog.activate(AppLocale.english);
    AppCatalog.replaceSpanish(spanishTable);
  });

  test('con el español activo, la estructura compartida sale en español', () {
    AppCatalog.activate(AppLocale.spanish);

    expect(AppStrings.navSearch, 'Buscar');
    expect(AppStrings.navLibrary, 'Biblioteca');
    expect(AppStrings.navDownloads, 'Descargas');
    expect(AppStrings.navProfile, 'Perfil');
    expect(AppStrings.sectionOnlyYours, 'Solo tuyo');
    expect(AppStrings.actionPlay, 'Reproducir');
    expect(AppStrings.downloadBarEtaLabel(4), 'Quedan 4s');
    expect(AppStrings.downloadBarEtaLabel(185), 'Quedan 3m 05s');
  });

  test('availabilityLabel diverge entre móvil y escritorio en español', () {
    AppCatalog.activate(AppLocale.spanish);

    expect(
      AppStrings.availabilityLabel(Availability.available, MeloraShell.mobile),
      'En tu servidor',
    );
    expect(
      AppStrings.availabilityLabel(Availability.available, MeloraShell.desktop),
      'En el servidor',
    );
    expect(
      AppStrings.availabilityLabel(
        Availability.notAvailable,
        MeloraShell.desktop,
      ),
      'No está en el servidor',
    );
  });

  test('con el inglés activo, la estructura compartida sale en inglés', () {
    AppCatalog.activate(AppLocale.english);

    expect(AppStrings.navSearch, 'Search');
    expect(AppStrings.navDownloads, 'Downloads');
    expect(AppStrings.sectionOnlyYours, 'Only yours');
    expect(AppStrings.downloadBarEtaLabel(185), 'ETA 3m 05s');
    expect(
      AppStrings.availabilityLabel(Availability.available, MeloraShell.mobile),
      'On your server',
    );
    expect(
      AppStrings.availabilityLabel(Availability.available, MeloraShell.desktop),
      'On server',
    );
  });
}
