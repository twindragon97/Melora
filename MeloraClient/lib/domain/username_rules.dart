/// Forma del nombre de usuario, la misma que valida el servidor
/// (`MeloraServer/src/melora/identity/account_rules.py`, `validate_username`):
/// de 1 a 64 caracteres entre letras ASCII, dígitos, `.`, `_` y `-`, y no solo
/// dígitos. El servidor no recorta, así que quien llama recorta antes.
library;

const int kUsernameMaxLength = 64;

final RegExp _usernamePattern = RegExp(r'^[A-Za-z0-9._-]{1,64}$');
final RegExp _onlyDigits = RegExp(r'^[0-9]+$');

bool isValidUsername(String username) =>
    _usernamePattern.hasMatch(username) && !_onlyDigits.hasMatch(username);
