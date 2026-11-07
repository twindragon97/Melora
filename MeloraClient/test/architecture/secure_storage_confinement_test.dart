// ADR-0017 punto 3: **nadie fuera de `lib/data/auth/token_store.dart` lee o
// escribe credenciales persistentes.** Ése es el invariante, y está escrito
// así en el propio ADR, que se adelantó a esta prueba: "debe vigilar el
// invariante [...] y no el nombre del paquete".
//
// La primera versión de esta prueba hacía justo lo contrario: buscaba la
// cadena `package:flutter_secure_storage`. La revisión de M4 señaló tres
// formas de burlarla, y las tres están cubiertas ahora:
//
// 1. **Persistir en claro desde fuera.** Escribir el refresh token a un
//    fichero con `dart:io` pasaba sin tocar la prueba, que es exactamente lo
//    que el punto 4 del ADR prohíbe ("nunca se escribe una credencial de
//    larga duración en un fichero sin cifrar"). Ahora se prohíbe cualquier
//    escritura a disco y cualquier paquete de persistencia fuera del fichero
//    exento.
// 2. **Un segundo fichero dentro del directorio.** La exención era por
//    directorio, pero el ADR dice "un único punto de acceso,
//    `lib/data/auth/token_store.dart`". Añadir otro almacén al lado pasaba
//    verde y se llevaba por delante el punto 2 ("solo el refresh token se
//    persiste"). Ahora la exención es **por fichero**.
// 3. **Reexportar o renombrar el tipo.** Un `export` del paquete ya se
//    detectaba; un `typedef` que le pusiera otro nombre, no. Ahora también.
//
// Segunda exención (enmienda M27 del ADR-0017, 2026-10-26): la caché de
// carátulas de ADR-0030, `lib/ui/artwork_provider.dart`, puede importar
// `path_provider` y escribir **bytes** (`writeAsBytes`), porque guarda
// imágenes y nunca una credencial. Es por fichero y acotada: no puede
// referenciar `flutter_secure_storage`, `token_store.dart` ni `lib/data/auth/`,
// y no puede usar `writeAsString` ni `openWrite`. Cualquier otro fichero que
// escriba a disco sigue siendo violación.
//
// Prohibir `dart:io` entero produciría falsos positivos: `layout_resolver` y
// `api_client` lo usan para `Platform`, que no persiste nada. Lo que se
// prohíbe es **escribir**, que es el verbo del invariante.

import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

class _Violation {
  const _Violation(this.path, this.reason);

  final String path;
  final String reason;

  @override
  String toString() => '$path: $reason';
}

/// El único fichero que puede custodiar credenciales persistentes.
const String _custodian = 'lib/data/auth/token_store.dart';

const String _secureStorageMarker = 'package:flutter_secure_storage';

final RegExp _reexportPattern = RegExp(
  '''export\\s+['"]package:flutter_secure_storage''',
);

/// Un alias público del tipo saca el almacén del fichero sin que la cadena
/// del paquete salga con él.
final RegExp _typedefAliasPattern = RegExp(
  r'typedef\s+\w+\s*=\s*FlutterSecureStorage',
);

/// Otros sitios donde se podría guardar una credencial. No es una lista
/// exhaustiva de todo lo que existe en pub.dev, y no pretende serlo: cubre lo
/// que este proyecto podría alcanzar sin añadir una dependencia nueva a
/// `pubspec.yaml`, y añadir una dependencia nueva de persistencia ya obliga a
/// pasar por un ADR (`.claude/rules/architecture.md`).
const List<String> _otherPersistencePackages = <String>[
  'package:shared_preferences',
  'package:path_provider',
  'package:hive',
  'package:sqflite',
  'package:localstorage',
];

/// Escribir a disco, con el nombre que sea. `dart:io` por sí solo no es una
/// violación -- `Platform` no persiste nada --, pero estos verbos sí.
const List<String> _diskWriteMarkers = <String>[
  'writeAsString',
  'writeAsBytes',
  'openWrite',
];

/// El único fichero, además del custodio, que escribe a disco: la caché de
/// carátulas (enmienda M27 del ADR-0017).
const String _artworkCache = 'lib/ui/artwork_provider.dart';

/// Lo que la caché de carátulas no puede tocar: el almacén de credenciales.
const List<String> _artworkCacheForbiddenReferences = <String>[
  _secureStorageMarker,
  'token_store.dart',
  'data/auth/',
];

/// La caché sólo guarda bytes de imagen; ningún texto.
const List<String> _artworkCacheForbiddenWrites = <String>[
  'writeAsString',
  'openWrite',
];

/// Segunda exención explícita de `path_provider`: el selector de la foto de
/// perfil lo usa solo para localizar la carpeta de caché de la app y borrar
/// las copias privadas de `image_picker`. No guarda nada ni escribe a disco.
const String _avatarPicker = 'lib/state/avatar_picker.dart';

List<_Violation> _violationsIn(String normalizedPath, String content) {
  if (normalizedPath == _avatarPicker) {
    final List<_Violation> violations = <_Violation>[];
    for (final String reference in _artworkCacheForbiddenReferences) {
      if (content.contains(reference)) {
        violations.add(_Violation(normalizedPath, 'toca $reference'));
      }
    }
    for (final String marker in _diskWriteMarkers) {
      if (content.contains(marker)) {
        violations.add(_Violation(normalizedPath, 'escribe a disco ($marker)'));
      }
    }
    return violations;
  }

  if (normalizedPath == _artworkCache) {
    final List<_Violation> violations = <_Violation>[];
    for (final String reference in _artworkCacheForbiddenReferences) {
      if (content.contains(reference)) {
        violations.add(_Violation(normalizedPath, 'toca $reference'));
      }
    }
    for (final String marker in _artworkCacheForbiddenWrites) {
      if (content.contains(marker)) {
        violations.add(_Violation(normalizedPath, 'escribe a disco ($marker)'));
      }
    }
    return violations;
  }

  if (normalizedPath == _custodian) {
    final List<_Violation> violations = <_Violation>[];
    if (_reexportPattern.hasMatch(content)) {
      violations.add(
        _Violation(normalizedPath, 'reexporta package:flutter_secure_storage'),
      );
    }
    if (_typedefAliasPattern.hasMatch(content)) {
      violations.add(
        _Violation(
          normalizedPath,
          'expone FlutterSecureStorage con otro nombre',
        ),
      );
    }
    return violations;
  }

  final List<_Violation> violations = <_Violation>[];
  if (content.contains(_secureStorageMarker)) {
    violations.add(
      _Violation(normalizedPath, 'importa package:flutter_secure_storage'),
    );
  }
  for (final String package in _otherPersistencePackages) {
    if (content.contains(package)) {
      violations.add(_Violation(normalizedPath, 'importa $package'));
    }
  }
  for (final String marker in _diskWriteMarkers) {
    if (content.contains(marker)) {
      violations.add(_Violation(normalizedPath, 'escribe a disco ($marker)'));
    }
  }
  return violations;
}

List<_Violation> _scanLib() {
  final List<_Violation> violations = <_Violation>[];
  for (final FileSystemEntity entity in Directory(
    'lib',
  ).listSync(recursive: true)) {
    if (entity is! File || !entity.path.endsWith('.dart')) {
      continue;
    }
    final String normalizedPath = entity.path.replaceAll('\\', '/');
    violations.addAll(_violationsIn(normalizedPath, entity.readAsStringSync()));
  }
  return violations;
}

void main() {
  test(
    'regla dura: solo token_store.dart custodia credenciales persistentes',
    () {
      expect(_scanLib(), isEmpty);
    },
  );

  group('casos negativos por forma de evasión (demuestran que se detecta)', () {
    test(
      'escribir el refresh token a un fichero desde lib/state/ se detecta',
      () {
        // El peor de todos, y el que el ADR punto 4 prohíbe con todas las
        // letras. La versión anterior de esta prueba lo dejaba pasar.
        final List<_Violation> violations = _violationsIn(
          'lib/state/session_controller.dart',
          "import 'dart:io';\n"
              "await File('melora.tok').writeAsString(refreshToken);\n",
        );
        expect(violations, hasLength(1));
        expect(violations.single.reason, contains('escribe a disco'));
      },
    );

    test('un segundo almacén dentro de lib/data/auth/ se detecta', () {
      // La exención es por fichero, no por directorio: el ADR dice "un único
      // punto de acceso".
      final List<_Violation> violations = _violationsIn(
        'lib/data/auth/lastfm_secret_store.dart',
        "import 'package:flutter_secure_storage/flutter_secure_storage.dart';\n",
      );
      expect(violations, hasLength(1));
      expect(violations.single.reason, contains('importa'));
    });

    test('renombrar el tipo con un typedef se detecta', () {
      final List<_Violation> violations = _violationsIn(
        _custodian,
        'typedef SecureBox = FlutterSecureStorage;\n',
      );
      expect(violations, hasLength(1));
      expect(violations.single.reason, contains('otro nombre'));
    });

    test('reexportar el paquete desde el custodio se detecta', () {
      final List<_Violation> violations = _violationsIn(
        _custodian,
        "export 'package:flutter_secure_storage/flutter_secure_storage.dart';\n",
      );
      expect(violations, hasLength(1));
      expect(violations.single.reason, contains('reexporta'));
    });

    test('guardar la credencial en shared_preferences se detecta', () {
      final List<_Violation> violations = _violationsIn(
        'lib/state/session_controller.dart',
        "import 'package:shared_preferences/shared_preferences.dart';\n",
      );
      expect(violations, hasLength(1));
      expect(violations.single.reason, contains('shared_preferences'));
    });

    test('importar el paquete fuera del custodio se detecta', () {
      final List<_Violation> violations = _violationsIn(
        'lib/state/session_controller.dart',
        "import 'package:flutter_secure_storage/flutter_secure_storage.dart';\n",
      );
      expect(violations, hasLength(1));
      expect(
        violations.single.reason,
        contains('package:flutter_secure_storage'),
      );
    });
  });

  group('exención acotada del selector de foto de perfil', () {
    test('puede usar path_provider pero no escribir a disco', () {
      expect(
        _violationsIn(
          _avatarPicker,
          "import 'package:path_provider/path_provider.dart';\n",
        ),
        isEmpty,
      );
      expect(
        _violationsIn(_avatarPicker, 'await f.writeAsBytes(b);\n'),
        hasLength(1),
      );
    });
  });

  group('exención acotada de la caché de carátulas (enmienda M27)', () {
    test('la caché puede usar path_provider y escribir bytes', () {
      expect(
        _violationsIn(
          _artworkCache,
          "import 'package:path_provider/path_provider.dart';\n"
          'await temp.writeAsBytes(bytes, flush: true);\n',
        ),
        isEmpty,
      );
    });

    test('la caché importando token_store.dart se detecta', () {
      final List<_Violation> violations = _violationsIn(
        _artworkCache,
        "import '../data/auth/token_store.dart';\n",
      );
      expect(violations, isNotEmpty);
      expect(violations.first.reason, contains('token_store.dart'));
    });

    test('la caché importando flutter_secure_storage se detecta', () {
      final List<_Violation> violations = _violationsIn(
        _artworkCache,
        "import 'package:flutter_secure_storage/flutter_secure_storage.dart';\n",
      );
      expect(violations, hasLength(1));
    });

    test('la caché importando algo de lib/data/auth/ se detecta', () {
      final List<_Violation> violations = _violationsIn(
        _artworkCache,
        "import '../data/auth/session_store.dart';\n",
      );
      expect(violations, hasLength(1));
      expect(violations.single.reason, contains('data/auth/'));
    });

    test('la caché usando writeAsString se detecta', () {
      final List<_Violation> violations = _violationsIn(
        _artworkCache,
        'await file.writeAsString(url);\n',
      );
      expect(violations, hasLength(1));
      expect(violations.single.reason, contains('writeAsString'));
    });

    test('la caché usando openWrite se detecta', () {
      final List<_Violation> violations = _violationsIn(
        _artworkCache,
        'final sink = file.openWrite();\n',
      );
      expect(violations, hasLength(1));
      expect(violations.single.reason, contains('openWrite'));
    });

    test(
      'otro fichero de lib/ui/ con path_provider sigue siendo violación',
      () {
        final List<_Violation> violations = _violationsIn(
          'lib/ui/other_cache.dart',
          "import 'package:path_provider/path_provider.dart';\n"
              'await f.writeAsBytes(bytes);\n',
        );
        expect(violations, hasLength(2));
        expect(
          violations.map((_Violation v) => v.reason).join(' '),
          contains('path_provider'),
        );
      },
    );
  });

  group('sanidad: no hay falsos positivos', () {
    test('el custodio puede usar el paquete sin reexportarlo ni renombrarlo', () {
      expect(
        _violationsIn(
          _custodian,
          "import 'package:flutter_secure_storage/flutter_secure_storage.dart';\n"
          'final FlutterSecureStorage _storage = const FlutterSecureStorage();\n',
        ),
        isEmpty,
      );
    });

    test('usar dart:io para Platform, sin escribir, no viola nada', () {
      // `layout_resolver.dart` y `api_client.dart` hacen exactamente esto:
      // prohibir `dart:io` entero los marcaría a los dos sin que ninguno
      // persista nada.
      expect(
        _violationsIn(
          'lib/app/layout_resolver.dart',
          "import 'dart:io';\nfinal bool esWindows = Platform.isWindows;\n",
        ),
        isEmpty,
      );
    });

    test('mencionar el paquete en un comentario no viola nada', () {
      expect(
        _violationsIn(
          'lib/state/session_controller.dart',
          '// TokenStore usa flutter_secure_storage internamente.\n',
        ),
        isEmpty,
      );
    });
  });
}
