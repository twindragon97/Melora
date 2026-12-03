// ADR-0045 (adenda): con contexto, una clave compuesta ausente cae al inglés,
// nunca a la traducción sin contexto (que puede significar otra cosa).

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/ui/strings/app_catalog.dart';
import 'package:melora_client/ui/strings/spanish.dart';

void main() {
  tearDown(() {
    AppCatalog.activate(AppLocale.english);
    AppCatalog.replaceSpanish(spanishTable);
  });

  test('sin entrada compuesta, el contexto cae al inglés y no a la simple', () {
    AppCatalog.replaceSpanish(const <String, String>{'Failed': 'Falló'});
    AppCatalog.activate(AppLocale.spanish);

    expect(AppCatalog.of('Failed'), 'Falló');
    expect(AppCatalog.of('Failed', context: 'count'), 'Failed');
  });

  test('con la entrada compuesta presente, devuelve la compuesta', () {
    AppCatalog.replaceSpanish(const <String, String>{
      'Failed': 'Falló',
      'Failed@@count': 'Fallidas',
    });
    AppCatalog.activate(AppLocale.spanish);

    expect(AppCatalog.of('Failed', context: 'count'), 'Fallidas');
    expect(AppCatalog.of('Failed'), 'Falló');
  });
}
