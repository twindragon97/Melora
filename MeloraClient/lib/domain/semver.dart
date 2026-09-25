/// Comparación SemVer para la puerta de versión de cliente (D-77,
/// `docs/decisions/0011-api-contract-and-versioning.md` §5). Dart puro.
///
/// B3 (revisión M2): la versión anterior de este fichero ignoraba el
/// prerelease y aceptaba ceros a la izquierda (`01`) y build metadata sin
/// validar, así que un cliente `1.0.0-beta` se creía compatible con un
/// `minimum_client_version` de `1.0.0` cuando el servidor
/// (`MeloraServer/src/melora/platform/semver.py`) lo habría rechazado con
/// `426` en toda ruta no exenta a partir de M3. Esta versión implementa la
/// misma precedencia (semver.org #11) y los mismos bordes que
/// `tests/unit/test_semver.py` del servidor.
library;

/// Cada componente numérico se acota en longitud, igual que hace el
/// servidor (`_MAX_NUMERIC_COMPONENT_DIGITS` en `platform/semver.py`, A1).
/// No porque `int.tryParse` de Dart necesite protección -- a diferencia del
/// `int()` de Python, devuelve `null` de forma segura y en tiempo constante
/// ante un componente de miles de dígitos, nunca lanza -- sino para no
/// depender de ese detalle de implementación del runtime y mantener el
/// mismo contrato explícito que el servidor.
const int _maxNumericComponentDigits = 18;
const int _maxIdentifierLength = 100;

/// `true` si [clientVersion] es estrictamente menor que [minimumVersion]
/// según la precedencia completa de SemVer (núcleo numérico + prerelease).
///
/// `false` si cualquiera de las dos no tiene forma SemVer reconocible: un
/// cliente o una configuración que no se pueden interpretar no bloquean la
/// conexión por su cuenta (mismo criterio de "fallar abierto" que
/// `is_client_version_too_old` del servidor aplica a la versión de un
/// cliente remoto no interpretable).
bool isClientVersionTooOld(String clientVersion, String minimumVersion) {
  final _ParsedVersion? client = _tryParseSemVer(clientVersion);
  final _ParsedVersion? minimum = _tryParseSemVer(minimumVersion);
  if (client == null || minimum == null) {
    return false;
  }
  return _precedenceOrder(client, minimum) < 0;
}

class _ParsedVersion {
  const _ParsedVersion(this.major, this.minor, this.patch, this.prerelease);

  final int major;
  final int minor;
  final int patch;

  /// `null` cuando la versión no tiene prerelease: precedencia mayor que
  /// cualquier prerelease del mismo núcleo (semver.org #11.3). Si no es
  /// `null`, cada elemento es un identificador ya separado por `.`.
  final List<String>? prerelease;
}

_ParsedVersion? _tryParseSemVer(String version) {
  final String trimmed = version.trim();

  final int plusIndex = trimmed.indexOf('+');
  final String withoutBuild = plusIndex == -1
      ? trimmed
      : trimmed.substring(0, plusIndex);
  if (plusIndex != -1 &&
      !_isValidDottedIdentifiers(trimmed.substring(plusIndex + 1))) {
    return null;
  }

  final int dashIndex = withoutBuild.indexOf('-');
  final String core = dashIndex == -1
      ? withoutBuild
      : withoutBuild.substring(0, dashIndex);
  final String? prereleaseRaw = dashIndex == -1
      ? null
      : withoutBuild.substring(dashIndex + 1);

  final List<String> coreParts = core.split('.');
  if (coreParts.length != 3) {
    return null;
  }
  final int? major = _parseNumericComponent(coreParts[0]);
  final int? minor = _parseNumericComponent(coreParts[1]);
  final int? patch = _parseNumericComponent(coreParts[2]);
  if (major == null || minor == null || patch == null) {
    return null;
  }

  List<String>? prerelease;
  if (prereleaseRaw != null) {
    if (!_isValidDottedIdentifiers(prereleaseRaw)) {
      return null;
    }
    prerelease = prereleaseRaw.split('.');
  }

  return _ParsedVersion(major, minor, patch, prerelease);
}

/// Un componente numérico del núcleo (`MAJOR`, `MINOR` o `PATCH`): `0`, o
/// dígitos sin cero a la izquierda (semver.org #2), acotado en longitud.
int? _parseNumericComponent(String value) {
  if (value.isEmpty ||
      value.length > _maxNumericComponentDigits ||
      !_isDigitsOnly(value)) {
    return null;
  }
  if (value.length > 1 && value.startsWith('0')) {
    return null;
  }
  return int.tryParse(value);
}

bool _isDigitsOnly(String value) {
  for (final int unit in value.codeUnits) {
    if (unit < 0x30 || unit > 0x39) {
      return false;
    }
  }
  return true;
}

/// Identificadores separados por `.` de prerelease o de build metadata
/// (semver.org #9, #10): cada uno no vacío, `[0-9A-Za-z-]+`, acotado en
/// longitud. A diferencia del núcleo, aquí **sí** se permiten ceros a la
/// izquierda en identificadores numéricos (semver.org no los prohíbe fuera
/// del núcleo, y el servidor tampoco los rechaza: `_prerelease_identifier_
/// key` en `platform/semver.py` no valida formato, solo compara).
bool _isValidDottedIdentifiers(String value) {
  if (value.isEmpty) {
    return false;
  }
  for (final String identifier in value.split('.')) {
    if (identifier.isEmpty ||
        identifier.length > _maxIdentifierLength ||
        !_isValidIdentifierCharset(identifier)) {
      return false;
    }
  }
  return true;
}

bool _isValidIdentifierCharset(String identifier) {
  for (final int unit in identifier.codeUnits) {
    final bool isDigit = unit >= 0x30 && unit <= 0x39;
    final bool isUpper = unit >= 0x41 && unit <= 0x5A;
    final bool isLower = unit >= 0x61 && unit <= 0x7A;
    final bool isHyphen = unit == 0x2D;
    if (!isDigit && !isUpper && !isLower && !isHyphen) {
      return false;
    }
  }
  return true;
}

/// Precedencia completa de SemVer (semver.org #11): negativo si [a] < [b],
/// cero si son iguales en precedencia, positivo si [a] > [b].
int _precedenceOrder(_ParsedVersion a, _ParsedVersion b) {
  if (a.major != b.major) {
    return a.major.compareTo(b.major);
  }
  if (a.minor != b.minor) {
    return a.minor.compareTo(b.minor);
  }
  if (a.patch != b.patch) {
    return a.patch.compareTo(b.patch);
  }

  // Núcleo idéntico: sin prerelease tiene precedencia mayor que con
  // prerelease (semver.org #11.3).
  if (a.prerelease == null && b.prerelease == null) {
    return 0;
  }
  if (a.prerelease == null) {
    return 1;
  }
  if (b.prerelease == null) {
    return -1;
  }

  final List<String> aIds = a.prerelease!;
  final List<String> bIds = b.prerelease!;
  final int commonLength = aIds.length < bIds.length
      ? aIds.length
      : bIds.length;
  for (int i = 0; i < commonLength; i++) {
    final int comparison = _comparePrereleaseIdentifier(aIds[i], bIds[i]);
    if (comparison != 0) {
      return comparison;
    }
  }
  // Un conjunto de identificadores que sea prefijo estricto del otro tiene
  // menor precedencia (semver.org #11.4.4).
  return aIds.length.compareTo(bIds.length);
}

int _comparePrereleaseIdentifier(String a, String b) {
  final bool aIsNumeric = _isDigitsOnly(a);
  final bool bIsNumeric = _isDigitsOnly(b);
  if (aIsNumeric && bIsNumeric) {
    // Ambos ya pasaron el tope de longitud en el parseo, así que
    // `int.parse` no puede lanzar aquí.
    return int.parse(a).compareTo(int.parse(b));
  }
  if (aIsNumeric != bIsNumeric) {
    // Los identificadores solo numéricos tienen siempre menor precedencia
    // que los alfanuméricos (semver.org #11.4.3).
    return aIsNumeric ? -1 : 1;
  }
  return a.compareTo(b);
}
