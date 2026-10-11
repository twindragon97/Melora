/// Resultados de dominio de los tres endpoints de catálogo de M6
/// (`docs/specifications/m6-catalog.md` §4). Mismo patrón cerrado que
/// `BootstrapResult` y `SessionListResult` (ADR-0016 punto 3): esta capa
/// solo traduce HTTP y `problem+json` a un resultado que la capa de estado
/// puede leer sin volver a mirar `dio`; ninguna regla de negocio vive aquí.
library;

import 'catalog_responses.dart';

/// Los tres códigos de `problem+json` que declaran estos endpoints
/// (`interfaces/http/routes/catalog.py`), más los dos cubos locales que ya
/// usa el resto de `data/api/` cuando no hay un `code` que traducir.
enum CatalogErrorCode {
  /// `404 not_found`: el artista o álbum pedido no existe.
  notFound,

  /// `400 validation.invalid_cursor`: el cursor de paginación no es válido.
  invalidCursor,

  /// `503 unavailable`: la base de datos del servidor no responde.
  unavailable,

  /// Sin respuesta -- red, tiempo de espera, TLS -- o un error sin
  /// `problem+json` interpretable.
  network,

  /// `200`, pero el cuerpo no encaja con el contrato: un campo requerido
  /// falta o llega con otro tipo (`catalog_responses.dart` lanza al
  /// parsear, y el repositorio lo traduce aquí).
  invalidResponse,
}

sealed class ArtistListResult {
  const ArtistListResult();
}

class ArtistListSuccess extends ArtistListResult {
  const ArtistListSuccess(this.response);

  final ArtistListResponse response;
}

class ArtistListFailure extends ArtistListResult {
  const ArtistListFailure(this.code);

  final CatalogErrorCode code;
}

sealed class ArtistDetailResult {
  const ArtistDetailResult();
}

class ArtistDetailSuccess extends ArtistDetailResult {
  const ArtistDetailSuccess(this.response);

  final ArtistDetailResponse response;
}

class ArtistDetailFailure extends ArtistDetailResult {
  const ArtistDetailFailure(this.code);

  final CatalogErrorCode code;
}

sealed class AlbumDetailResult {
  const AlbumDetailResult();
}

class AlbumDetailSuccess extends AlbumDetailResult {
  const AlbumDetailSuccess(this.response);

  final AlbumDetailResponse response;
}

class AlbumDetailFailure extends AlbumDetailResult {
  const AlbumDetailFailure(this.code, {this.retryAfter});

  final CatalogErrorCode code;

  /// Cuánto pide esperar el servidor, si lo dijo (`429`/`503`). Solo lo usa
  /// el sondeo de ADR-0009 §1 (regla de higiene "ante error, no machaques");
  /// el resto de llamadas a `getAlbum` lo ignora.
  ///
  /// Sale de la cabecera `Retry-After`, y si no estuviera, del campo
  /// `retry_after_s` del cuerpo `problem+json`. Hoy los dos caminos que lo
  /// mandan (`429` del limitador y `503` del catálogo) ponen **las dos cosas**,
  /// así que la lectura del cuerpo es fidelidad al contrato y no el arreglo de
  /// un hueco: el porqué está en `catalog_repository.dart#_retryAfter`, junto
  /// con la corrección de lo que este comentario afirmaba antes.
  ///
  /// `null` si no venía ninguno de los dos o si el fallo no vino de una
  /// respuesta HTTP (sin red).
  final Duration? retryAfter;
}
