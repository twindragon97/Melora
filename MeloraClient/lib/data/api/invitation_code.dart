/// Código de invitación: 26 caracteres Crockford (ADR-0039 §2). La app acepta
/// el código o el enlace entero `http(s)://host[:puerto]/invite/{código}`
/// (D-333) y lo normaliza igual que el servidor antes de preguntar nada.
library;

const int kInviteCodeLength = 26;

/// Crockford base32: sin I, L, O ni U.
const String _crockfordAlphabet = '0123456789ABCDEFGHJKMNPQRSTVWXYZ';

/// Si [pasted] es un enlace `http(s)://…/invite/{código}` devuelve el tramo
/// del código; en cualquier otro caso devuelve el texto tal cual.
String extractInviteCode(String pasted) {
  final String trimmed = pasted.trim();
  final Uri? uri = Uri.tryParse(trimmed);
  if (uri == null || (uri.scheme != 'http' && uri.scheme != 'https')) {
    return trimmed;
  }
  final List<String> segments = uri.pathSegments;
  final int marker = segments.lastIndexOf('invite');
  if (marker == -1 || marker + 1 >= segments.length) {
    return trimmed;
  }
  return segments[marker + 1];
}

/// Mayúsculas; sin guiones ni espacios; `O` es `0` e `I` y `L` son `1`. La
/// comparte el código de reset (M24a-4), que se normaliza igual.
String canonicalizeCrockford(String text) => text
    .toUpperCase()
    .replaceAll(RegExp(r'[-\s]'), '')
    .replaceAll('O', '0')
    .replaceAll('I', '1')
    .replaceAll('L', '1');

/// Devuelve el código canónico de 26 caracteres, o `null` si lo pegado no lo
/// es. Mayúsculas; sin guiones ni espacios; `O` es `0` e `I` y `L` son `1`.
String? normalizeInviteCode(String pasted) {
  final String normalized = canonicalizeCrockford(extractInviteCode(pasted));
  if (normalized.length != kInviteCodeLength) {
    return null;
  }
  for (final int unit in normalized.codeUnits) {
    if (!_crockfordAlphabet.contains(String.fromCharCode(unit))) {
      return null;
    }
  }
  return normalized;
}
