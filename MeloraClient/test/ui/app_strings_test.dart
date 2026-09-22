// Regresión: varios textos con interpolación perdieron su variable al editarse
// desde la shell (`'Listener since '`, `' match'`, …) y salían incompletos en
// pantalla.

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

void main() {
  test('los textos interpolados conservan su variable', () {
    expect(AppStrings.profileMemberSince(2023), 'Listener since 2023');
    expect(AppStrings.profileServerVersion('1.6.2'), 'Version 1.6.2');
    expect(AppStrings.needsPickConfidenceLabel('High'), 'High match');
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
