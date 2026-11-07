/// Modelo del cuerpo `200` de `GET /api/v1/me/bootstrap`
/// (`docs/specifications/m5-bootstrap-permissions.md` §4, ADR-0011 §5).
///
/// Es la llamada que sustituye a la suposición: hasta M4 la app copiaba el
/// usuario de demostración de M0 y le cambiaba tres campos, así que cualquiera
/// que iniciase sesión se convertía en Owner **dentro de la aplicación**.
///
/// Parseo tolerante a mano, como el resto de `data/api/` (ADR-0016 punto 9,
/// sin generación de código): un campo que este modelo no lee se ignora, y uno
/// con tipo inesperado cae a un valor por defecto seguro en vez de lanzar
/// (ADR-0011 §1). Quien decide si el cuerpo sirve es [isWellFormed], no el
/// parseo.
library;

import '../../domain/user.dart';

class BootstrapUserResponse {
  const BootstrapUserResponse({
    required this.id,
    required this.username,
    required this.displayName,
    required this.email,
    required this.role,
    required this.createdAt,
    this.avatarVersion,
  });

  factory BootstrapUserResponse.fromJson(Map<String, dynamic> json) {
    return BootstrapUserResponse(
      id: _stringOr(json['id'], ''),
      username: _stringOr(json['username'], ''),
      displayName: _stringOr(json['display_name'], ''),
      email: _stringOr(json['email'], ''),
      // Un rol desconocido cae a `listener`, el paquete **más pequeño**. Es
      // la caída segura: si un servidor más nuevo inventa un rol, la app
      // pinta la etiqueta que no entiende como la menos privilegiada en vez
      // de asumir lo contrario. Y da igual para la autorización, porque
      // quien decide qué se enseña es `permissions`, no esto.
      role: Role.fromWire(_stringOr(json['role'], '')) ?? Role.listener,
      createdAt: DateTime.tryParse(_stringOr(json['created_at'], '')),
      // Tolerante: `null`, ausente o de otro tipo es «sin foto».
      avatarVersion: switch (json['avatar_version']) {
        final String version when version.isNotEmpty => version,
        _ => null,
      },
    );
  }

  /// Versión de la foto de perfil; `null` si no hay.
  final String? avatarVersion;

  final String id;
  final String username;
  final String displayName;
  final String email;
  final Role role;

  /// Cuándo se creó la cuenta. `null` si el servidor no la manda -- uno más
  /// antiguo que este campo -- o si no se puede interpretar. La pantalla de
  /// perfil la usa para "member since"; sin ella, **no se inventa**: antes
  /// se tomaba la del usuario de demostración y una cuenta nueva veía la
  /// fecha de otra.
  final DateTime? createdAt;
}

class BootstrapResponse {
  const BootstrapResponse({
    required this.user,
    required this.permissions,
    required this.permissionsVersion,
    required this.serverFeatures,
  });

  factory BootstrapResponse.fromJson(Map<String, dynamic> json) {
    final Object? userJson = json['user'];
    final Object? permissionsJson = json['permissions'];
    final Object? featuresJson = json['server_features'];
    return BootstrapResponse(
      user: userJson is Map<String, dynamic>
          ? BootstrapUserResponse.fromJson(userJson)
          : const BootstrapUserResponse(
              id: '',
              username: '',
              displayName: '',
              email: '',
              role: Role.listener,
              createdAt: null,
            ),
      permissions: permissionsJson is List
          ? Permission.setFromWire(permissionsJson)
          : const <Permission>{},
      permissionsVersion: _intOr(json['permissions_version'], 0),
      serverFeatures: featuresJson is List
          ? featuresJson.whereType<String>().toSet()
          : const <String>{},
    );
  }

  final BootstrapUserResponse user;
  final Set<Permission> permissions;
  final int permissionsVersion;
  final Set<String> serverFeatures;

  /// Qué hace falta para poder dibujar la app con honestidad.
  ///
  /// **`permissions` vacío no invalida el cuerpo**, y es deliberado: un
  /// usuario puede legítimamente no tener ninguno, y tratar eso como cuerpo
  /// roto sería volver a adivinar. Lo que sí invalida es que falte la
  /// identidad: sin `id` ni `username` no hay a quién pintar, y un `200` así
  /// es un servidor que no está cumpliendo el contrato.
  ///
  /// `permissions_version` debe ser positivo: la columna arranca en 1, así
  /// que un `0` significa que el campo no llegó o llegó con otro tipo.
  bool get isWellFormed =>
      user.id.isNotEmpty &&
      user.username.isNotEmpty &&
      permissionsVersion > 0;

  @override
  String toString() =>
      'BootstrapResponse(username: ${user.username}, '
      'permisos: ${permissions.length}, versión: $permissionsVersion)';
}

String _stringOr(Object? value, String fallback) {
  return value is String ? value : fallback;
}

int _intOr(Object? value, int fallback) {
  return value is int ? value : fallback;
}
