/// Resultado de dominio de `GET /api/v1/me/bootstrap`
/// (`docs/specifications/m5-bootstrap-permissions.md` §4.4).
///
/// Solo dos casos, y esa escasez es la decisión: **o sabemos quién eres, o no
/// lo sabemos**. No hay un tercer estado de "más o menos", porque el tercer
/// estado era precisamente el fallo que M5 vino a corregir: hasta M4, ocho
/// pantallas interpretaban un conjunto de permisos vacío como "finge que es
/// un Listener", así que un bootstrap fallido producía una app que funciona,
/// se ve bien y esconde la administración sin decir por qué.
///
/// El owner lo decidió el 2026-09-28 (§11, P3): error visible con reintentar,
/// y no se entra hasta resolverlo.
library;

import 'bootstrap_response.dart';

sealed class BootstrapResult {
  const BootstrapResult();
}

class BootstrapSuccess extends BootstrapResult {
  const BootstrapSuccess(this.response);

  final BootstrapResponse response;
}

/// Sin respuesta, `5xx`, o un `200` que no encaja con el contrato.
///
/// Un `401` no llega aquí sin más: `SessionInterceptor` ya lo convierte en un
/// reintento con el token nuevo o en el final de la sesión.
class BootstrapFailure extends BootstrapResult {
  const BootstrapFailure();
}
