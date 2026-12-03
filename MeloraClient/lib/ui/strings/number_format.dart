import 'app_catalog.dart';

/// Entero con separador de miles según el idioma activo.
///
/// Inglés: coma desde 4 cifras («1,234»). Español: sin separador con 4 cifras
/// («1234», como indica el DPD de la RAE) y punto desde 5 («12.480»). El punto
/// es elección nuestra por ser el uso común: la RAE recomienda un espacio fino
/// («12 480») y desaconseja el punto por ambiguo (m30-appearance.md §6).
String formatGroupedInt(int value) {
  final bool isSpanish = AppCatalog.active == AppLocale.spanish;
  final String digits = '${value.abs()}';
  final String sign = value < 0 ? '-' : '';
  if (isSpanish && digits.length <= 4) {
    return '$sign$digits';
  }
  final String separator = isSpanish ? '.' : ',';
  final StringBuffer buffer = StringBuffer(sign);
  for (int i = 0; i < digits.length; i++) {
    if (i != 0 && (digits.length - i) % 3 == 0) {
      buffer.write(separator);
    }
    buffer.write(digits[i]);
  }
  return buffer.toString();
}

/// Decimal con [fractionDigits] cifras; con [trimZero] se quita el «.0»
/// final. En español el separador decimal es la coma.
String formatDecimal(
  double value, {
  int fractionDigits = 1,
  bool trimZero = false,
}) {
  String text = value.toStringAsFixed(fractionDigits);
  if (trimZero && text.endsWith('.0')) {
    text = text.substring(0, text.length - 2);
  }
  return AppCatalog.active == AppLocale.spanish
      ? text.replaceAll('.', ',')
      : text;
}
