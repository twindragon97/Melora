// ADR-0045 (adenda): los marcadores se rellenan en UNA pasada, así que un
// valor que contiene otro marcador no se reescribe.

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/ui/strings/app_catalog.dart';
import 'package:melora_client/ui/strings/app_strings.dart';
import 'package:melora_client/ui/strings/spanish.dart';

void main() {
  tearDown(() {
    AppCatalog.activate(AppLocale.english);
    AppCatalog.replaceSpanish(spanishTable);
  });

  group('AppCatalog.fill', () {
    test('rellena los marcadores', () {
      expect(AppCatalog.fill('{a} y {b}', {'a': '1', 'b': '2'}), '1 y 2');
    });

    test('un marcador sin valor queda literal', () {
      expect(AppCatalog.fill('{a} y {b}', {'a': '1'}), '1 y {b}');
    });

    test('un valor que contiene otro marcador no se reinyecta', () {
      expect(AppCatalog.fill('{a} y {b}', {'a': '{b}', 'b': 'X'}), '{b} y X');
    });
  });

  group('auditoría: el nombre visible no suplanta al objetivo', () {
    test('auditDisabled en inglés', () {
      expect(
        AppStrings.auditDisabled('{target}', 'Luis'),
        '{target} disabled account Luis',
      );
    });

    test('auditDisabled en español', () {
      AppCatalog.activate(AppLocale.spanish);
      expect(
        AppStrings.auditDisabled('{target}', 'Luis'),
        '{target} desactivó la cuenta Luis',
      );
    });

    test('auditRoleChanged con antes y después', () {
      expect(
        AppStrings.auditRoleChanged('{target}', 'Luis', 'User', 'Admin'),
        '{target} changed the role of Luis from User to Admin',
      );
    });

    test('auditSubtitle con objetivo', () {
      expect(
        AppStrings.auditSubtitle('{actor}', '{target}', 'Luis'),
        '{actor} · actor {target} · target Luis',
      );
    });
  });
}
