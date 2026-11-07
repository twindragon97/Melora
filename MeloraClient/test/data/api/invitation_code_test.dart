/// M24a-3 C3: normalización del código de invitación y extracción desde el
/// enlace entero (ADR-0039 §2, D-333).
library;

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/invitation_code.dart';

const String _canonical = '01HZX3K9M4N7P2Q5R8S6T0V1WA';

void main() {
  group('normalizeInviteCode', () {
    test('un código canónico queda igual', () {
      expect(normalizeInviteCode(_canonical), _canonical);
    });

    test('minúsculas, guiones y espacios se quitan', () {
      expect(
        normalizeInviteCode('  01hzx-3k9m4 - n7p2q5-r8s6t0-v1wa '),
        _canonical,
      );
    });

    test('O es 0 e I y L son 1', () {
      expect(normalizeInviteCode('OIHZX3K9M4N7P2Q5R8S6T0VLWA'), _canonical);
    });

    test('la U no existe en Crockford', () {
      expect(normalizeInviteCode('U1HZX3K9M4N7P2Q5R8S6T0V1WA'), isNull);
    });

    test('longitud distinta de 26 es nula', () {
      expect(normalizeInviteCode(_canonical.substring(1)), isNull);
      expect(normalizeInviteCode('${_canonical}A'), isNull);
      expect(normalizeInviteCode(''), isNull);
    });
  });

  group('extractInviteCode', () {
    test('de un enlace con puerto', () {
      expect(
        extractInviteCode('http://10.0.2.2:8000/invite/$_canonical'),
        _canonical,
      );
    });

    test('de un enlace https con consulta y espacios', () {
      expect(
        extractInviteCode(' https://music.melora.io/invite/$_canonical?x=1 '),
        _canonical,
      );
    });

    test('un texto que no es enlace se devuelve recortado', () {
      expect(extractInviteCode(' $_canonical '), _canonical);
    });

    test('un enlace sin /invite/ no se interpreta', () {
      const String link = 'https://music.melora.io/other/$_canonical';
      expect(extractInviteCode(link), link);
    });

    test('barra final y fragmento no cuentan', () {
      expect(
        extractInviteCode('https://h.io/invite/$_canonical/'),
        _canonical,
      );
      expect(
        extractInviteCode('https://h.io/invite/$_canonical#frag'),
        _canonical,
      );
    });

    test('con /invite/ repetido manda el último, como el servidor', () {
      expect(
        extractInviteCode('https://h.io/invite/invite/$_canonical'),
        _canonical,
      );
    });

    test('un enlace sin esquema no se interpreta (el servidor sí lo haría)', () {
      const String link = 'music.melora.io/invite/$_canonical';
      expect(extractInviteCode(link), link);
      expect(normalizeInviteCode(link), isNull);
    });

    test('normaliza un enlace entero', () {
      expect(
        normalizeInviteCode(
          'http://host:8000/invite/${_canonical.toLowerCase()}',
        ),
        _canonical,
      );
    });
  });
}
