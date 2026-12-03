// Regresión: varios textos con interpolación perdieron su variable al editarse
// desde la shell (`'Listener since '`, `' match'`, …) y salían incompletos en
// pantalla.

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/matching_responses.dart' show MatchBand;
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

void main() {
  test('los textos interpolados conservan su variable', () {
    // `profileMeta` es la que se pinta de verdad. Había además una
    // `profileMemberSince` con el mismo texto que no usaba ninguna
    // pantalla: se retiró en M5 al cambiar la etiqueta, en vez de
    // arrastrar una cadena muerta con el texto viejo.
    expect(
      AppStrings.profileMeta(2023, 12),
      'Member since 2023 · 12 liked songs',
    );
    // Y el singular, que es donde se cuela una 's' de más.
    expect(AppStrings.profileMeta(2023, 1), 'Member since 2023 · 1 liked song');
    expect(AppStrings.profileServerVersion('1.6.2'), 'Version 1.6.2');
    expect(AppStrings.needsPickConfidenceLabel(MatchBand.high), 'High match');
    expect(
      AppStrings.needsPickExplanation('Thunderstruck'),
      contains('“Thunderstruck”'),
    );
  });

  test('compactCount agrupa miles como el prototipo', () {
    expect(AppStrings.compactCount(7), '7');
    expect(AppStrings.compactCount(186), '186');
    expect(AppStrings.compactCount(12480), '12,480');
    expect(AppStrings.compactCount(1234567), '1,234,567');
  });

  test('desktopDownloadRowMeta muestra guiones si descarga sin velocidad', () {
    expect(
      AppStrings.desktopDownloadRowMeta(
        const DownloadProgress(
          percent: 0.4,
          phase: 'fetching',
          downloadedBytes: 4000000,
          totalBytes: 10000000,
        ),
      ),
      '4.0 MB / 10.0 MB · — · ETA —',
    );
    expect(
      AppStrings.desktopDownloadRowMeta(
        const DownloadProgress(
          percent: 1,
          phase: 'postprocessing',
          downloadedBytes: 10000000,
          totalBytes: 10000000,
        ),
      ),
      '10.0 MB / 10.0 MB',
    );
  });

  test('serverFreeSpaceBytes usa MB por debajo de 1 GB', () {
    expect(AppStrings.serverFreeSpaceBytes(400000000), '400 MB');
    expect(AppStrings.serverFreeSpaceBytes(1000000000), '1 GB');
    expect(AppStrings.serverFreeSpaceBytes(0), '0 MB');
    expect(AppStrings.serverFreeSpaceBytes(50000000000), '50 GB');
  });

  test('adminStorageBytes pasa a TB a partir de 1000 GB', () {
    expect(AppStrings.adminStorageBytes(50000000000), '50 GB');
    expect(AppStrings.adminStorageBytes(1200000000000), '1.2 TB');
  });

  test('accountSessionSub nunca incluye ciudad ni IP (D-28)', () {
    expect(
      AppStrings.accountSessionSub('Android', const Duration(minutes: 4)),
      'Android · 4 min ago',
    );
    expect(
      AppStrings.accountSessionSub('Windows', const Duration(hours: 20)),
      'Windows · 20 h ago',
    );
    expect(
      AppStrings.accountSessionSub('iPadOS', const Duration(days: 6)),
      'iPadOS · 6 days ago',
    );
  });
}
