// M30 idioma, tramo 13: restablecer contraseña y acciones de pista (ADR-0045).

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/ui/strings/app_catalog.dart';
import 'package:melora_client/ui/strings/app_strings.dart';
import 'package:melora_client/ui/strings/spanish.dart';

void main() {
  tearDown(() {
    AppCatalog.activate(AppLocale.english);
    AppCatalog.replaceSpanish(spanishTable);
  });

  test('restablecer contraseña y avisos de sesión, en español', () {
    AppCatalog.activate(AppLocale.spanish);

    expect(AppStrings.resetPasswordTitle, 'Restablecer contraseña');
    expect(AppStrings.resetPasswordNewLabel, 'Contraseña nueva');
    expect(
      AppStrings.resetPasswordRateLimited(12),
      'Demasiados intentos. Espera 12 s e inténtalo de nuevo.',
    );
    expect(
      AppStrings.loginMessageForRevocation('password_changed'),
      'Tu contraseña se ha cambiado. Vuelve a entrar.',
    );
    expect(
      AppStrings.loginRateLimitedMessage(30),
      'Demasiados intentos. Inténtalo de nuevo en 30 s.',
    );
  });

  test('acciones de pista y avisos de descarga, en español', () {
    AppCatalog.activate(AppLocale.spanish);

    expect(AppStrings.trackActionsSheetTitle, 'Opciones de la pista');
    expect(AppStrings.addToPlaylistRowSubtitle(4), '4 · privada');
    expect(AppStrings.addedToPlaylist('Rock'), 'Añadida a Rock');
    expect(AppStrings.favAdded, 'Añadida a tus favoritos');
    expect(
      AppStrings.downloadAlreadyOnServer('Thunderstruck'),
      '«Thunderstruck» ya está en tu servidor',
    );
    expect(
      AppStrings.toastBatchPartial(2, 3, 'Mix'),
      '2 de 3 en tu servidor · Mix',
    );
    expect(AppStrings.toastSongsCount(1), '1 canción');
    expect(AppStrings.toastSongsCount(5), '5 canciones');
    expect(
      AppStrings.bulkDeferralMessage(7, 5),
      '7 canciones se descargarán ahora. Las otras 5 empezarán '
      'automáticamente cuando se libere tu límite diario.',
    );
    expect(
      AppStrings.bulkDeferralMessage(1, 1),
      '1 canción se descargará ahora. 1 más empezará '
      'automáticamente cuando se libere tu límite diario.',
    );
    expect(AppStrings.cancel, 'Cancelar');
    expect(AppStrings.close, 'Cerrar');
  });

  test('el inglés visible no cambia', () {
    expect(
      AppStrings.resetPasswordRateLimited(12),
      'Too many attempts. Wait 12 s and try again.',
    );
    expect(
      AppStrings.loginRateLimitedMessage(30),
      'Too many attempts. Try again in 30s.',
    );
    expect(AppStrings.addToPlaylistRowSubtitle(4), '4 · private');
    expect(AppStrings.addedToPlaylist('Rock'), 'Added to Rock');
    expect(
      AppStrings.downloadPreviousFailureSkipped('X'),
      '“X” failed before. Use “Try again” to retry it.',
    );
    expect(AppStrings.toastSongsCount(1), '1 songs');
    expect(
      AppStrings.bulkDeferralMessage(1, 1),
      '1 songs will download now. The other 1 will start '
      'automatically as your daily limit frees up.',
    );
    expect(
      AppStrings.toastBatchPartial(2, 3, 'Mix'),
      '2 of 3 on your server · Mix',
    );
  });
}
