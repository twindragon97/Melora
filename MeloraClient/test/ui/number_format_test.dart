// M30 idioma: números en español (miles y decimales).

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/ui/strings/app_catalog.dart';
import 'package:melora_client/ui/strings/app_strings.dart';
import 'package:melora_client/ui/strings/number_format.dart';
import 'package:melora_client/ui/strings/spanish.dart';

void main() {
  tearDown(() {
    AppCatalog.activate(AppLocale.english);
    AppCatalog.replaceSpanish(spanishTable);
  });

  test('formatGroupedInt en inglés', () {
    expect(formatGroupedInt(0), '0');
    expect(formatGroupedInt(999), '999');
    expect(formatGroupedInt(1234), '1,234');
    expect(formatGroupedInt(12480), '12,480');
    expect(formatGroupedInt(1234567), '1,234,567');
    expect(formatGroupedInt(-12480), '-12,480');
  });

  test('formatGroupedInt en español: punto desde 5 cifras', () {
    AppCatalog.activate(AppLocale.spanish);
    expect(formatGroupedInt(0), '0');
    expect(formatGroupedInt(999), '999');
    expect(formatGroupedInt(1234), '1234');
    expect(formatGroupedInt(12480), '12.480');
    expect(formatGroupedInt(1234567), '1.234.567');
    expect(formatGroupedInt(-12480), '-12.480');
    expect(formatGroupedInt(-1234), '-1234');
  });

  test('formatDecimal en inglés', () {
    expect(formatDecimal(1.5), '1.5');
    expect(formatDecimal(2.0), '2.0');
    expect(formatDecimal(2.0, trimZero: true), '2');
    expect(formatDecimal(0.04), '0.0');
    expect(formatDecimal(0.04, fractionDigits: 2), '0.04');
  });

  test('formatDecimal en español: coma decimal', () {
    AppCatalog.activate(AppLocale.spanish);
    expect(formatDecimal(1.5), '1,5');
    expect(formatDecimal(2.0), '2,0');
    expect(formatDecimal(2.0, trimZero: true), '2');
    expect(formatDecimal(0.04), '0,0');
    expect(formatDecimal(0.04, fractionDigits: 2), '0,04');
  });

  test('llamadores reales según el idioma', () {
    expect(AppStrings.serverCardDiskBytes(1500000000000), '1.5 TB');
    expect(AppStrings.compactCount(12480), '12,480');
    expect(AppStrings.storageCacheBytes(1572864), '1.5 MB');

    AppCatalog.activate(AppLocale.spanish);
    expect(AppStrings.serverCardDiskBytes(1500000000000), '1,5 TB');
    expect(AppStrings.serverCardDiskBytes(2000000000000), '2 TB');
    expect(AppStrings.compactCount(12480), '12.480');
    expect(AppStrings.compactCount(1234), '1234');
    expect(AppStrings.storageCacheBytes(1572864), '1,5 MB');
    expect(AppStrings.adminStorageBytes(2500000000000), '2,5 TB');
  });
}
