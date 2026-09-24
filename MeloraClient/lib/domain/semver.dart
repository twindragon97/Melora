/// Comparación SemVer para la puerta de versión de cliente (D-77,
/// `docs/decisions/0011-api-contract-and-versioning.md` §5). Dart puro.
library;

/// `true` si [clientVersion] es estrictamente menor que [minimumVersion].
///
/// Compara solo `MAJOR.MINOR.PATCH`; prerelease y build metadata no se usan
/// todavía en Melora. Si cualquiera de las dos versiones no tiene forma
/// SemVer reconocible, devuelve `false`: el mismo trato que le da el
/// servidor a una versión con forma extraña
/// (`melora/interfaces/http/client_version_gate.py`) — nunca se rechaza un
/// cliente por una versión que no se pudo interpretar.
bool isClientVersionTooOld(String clientVersion, String minimumVersion) {
  final List<int>? client = _parseSemVer(clientVersion);
  final List<int>? minimum = _parseSemVer(minimumVersion);
  if (client == null || minimum == null) {
    return false;
  }
  for (int i = 0; i < 3; i++) {
    if (client[i] != minimum[i]) {
      return client[i] < minimum[i];
    }
  }
  return false;
}

List<int>? _parseSemVer(String version) {
  final String core = version.split('-').first.split('+').first;
  final List<String> parts = core.split('.');
  if (parts.length != 3) {
    return null;
  }
  final List<int> numbers = <int>[];
  for (final String part in parts) {
    final int? value = int.tryParse(part);
    if (value == null || value < 0) {
      return null;
    }
    numbers.add(value);
  }
  return numbers;
}
