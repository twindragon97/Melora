// M30 idioma, tramo 7: Linked accounts -> Last.fm (ADR-0045).

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/ui/strings/app_catalog.dart';
import 'package:melora_client/ui/strings/app_strings.dart';
import 'package:melora_client/ui/strings/spanish.dart';

void main() {
  tearDown(() {
    AppCatalog.activate(AppLocale.english);
    AppCatalog.replaceSpanish(spanishTable);
  });

  test('con el español activo, las cadenas fijas devuelven español', () {
    AppCatalog.activate(AppLocale.spanish);

    expect(AppStrings.lastFmTitle, 'Last.fm');
    expect(AppStrings.lastFmConnectTitle, 'Conecta tu Last.fm');
    expect(AppStrings.lastFmConnect, 'Conectar');
    expect(AppStrings.lastFmDisconnect, 'Desconectar');
    expect(AppStrings.lastFmIAuthorized, 'Ya autoricé');
    expect(AppStrings.lastFmPerkScrobbling, 'Scrobbling automático');
    expect(AppStrings.lastFmPerkLovedTracks, 'Tus favoritos sincronizados');
    expect(AppStrings.lastFmRecentTitle, 'Scrobbles recientes');
    expect(
      AppStrings.lastFmErrorRateLimited,
      'Demasiados intentos. Espera un momento e inténtalo de nuevo.',
    );
  });

  test('las funciones con marcador se rellenan en español', () {
    AppCatalog.activate(AppLocale.spanish);

    expect(
      AppStrings.lastFmConnectedAs('joel_rocks'),
      'Conectado como joel_rocks',
    );
    expect(AppStrings.lastFmExpiresAt('10:30'), 'Caduca a las 10:30');
    expect(
      AppStrings.lastFmLovedImporting(3, 10),
      'Importando tus favoritos · 3 de 10',
    );
    expect(AppStrings.lastFmLovedUpToDate(1), 'Al día · 1 favorito');
    expect(AppStrings.lastFmLovedUpToDate(4), 'Al día · 4 favoritos');
    expect(AppStrings.lastFmUnconfirmed(1), '1 scrobble sin confirmar');
    expect(AppStrings.lastFmUnconfirmed(5), '5 scrobbles sin confirmar');
    expect(AppStrings.lastFmRetryTitle(2), '¿Reintentar 2 scrobbles?');
    expect(
      AppStrings.lastFmDisconnectConfirmBodyFor(3),
      'Melora borrará su copia de tu acceso a Last.fm. Para revocar también '
      'el acceso de Melora en Last.fm, gestiona tus apps allí. '
      '3 scrobbles que Last.fm aún no ha confirmado se descartarán.',
    );
  });

  test('en inglés el texto visible no cambia', () {
    AppCatalog.activate(AppLocale.english);

    expect(
      AppStrings.lastFmConnectedAs('joel_rocks'),
      'Connected as joel_rocks',
    );
    expect(AppStrings.lastFmRetryTitle(2), 'Retry 2 scrobbles?');
    expect(
      AppStrings.lastFmDisconnectConfirmBodyFor(1),
      "Melora will delete its copy of your Last.fm access. To revoke Melora's "
      'access on Last.fm too, manage your apps there. '
      '1 scrobble not yet confirmed by Last.fm will be discarded.',
    );
  });
}
