/// Cuerpo de `POST /api/v1/auth/login` (`docs/specifications/m3-login.md`
/// §3.1).
library;

class LoginRequest {
  const LoginRequest({
    required this.username,
    required this.password,
    required this.rememberDevice,
    this.deviceId,
    this.deviceName,
    this.platform,
  });

  final String username;
  final String password;

  /// En M3 se persiste en la sesión pero no tiene efecto observable: su
  /// efecto (TTL del refresh y persistencia en el cliente) es de M4.
  final bool rememberDevice;

  /// D-96: identificador del aparato, generado por el cliente.
  final String? deviceId;
  final String? deviceName;
  final String? platform;

  Map<String, dynamic> toJson() {
    return <String, dynamic>{
      'username': username,
      'password': password,
      'remember_device': rememberDevice,
      // Ausente cuando el cliente no pudo guardarlo: el servidor lo
      // trata como "aparato desconocido" y no revoca nada.
      if (deviceId != null) 'device_id': deviceId,
      if (deviceName != null) 'device_name': deviceName,
      if (platform != null) 'platform': platform,
    };
  }

  /// Redactado a propósito: la contraseña nunca aparece en un `print` de
  /// depuración ni en el mensaje de una excepción que envuelva esta
  /// petición.
  @override
  String toString() => 'LoginRequest(username: $username)';
}
