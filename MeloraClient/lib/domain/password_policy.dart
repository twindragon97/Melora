/// Política de contraseña (ADR-0006 §4), en caracteres. El servidor es quien
/// decide en último término (listas de contraseñas comunes, nombre del
/// servidor); esto solo evita gastar un intento del límite en lo que seguro
/// falla.
library;

const int kPasswordMinLength = 10;
const int kPasswordMaxLength = 256;

bool isPasswordLengthValid(String password) {
  final int length = password.runes.length;
  return length >= kPasswordMinLength && length <= kPasswordMaxLength;
}
