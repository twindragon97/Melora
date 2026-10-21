/// Analizador de Server-Sent Events (`text/event-stream`) sin dependencias.
///
/// Reglas del formato que se respetan: líneas terminadas en `\n`, `\r\n` o
/// `\r`; una línea en blanco cierra el evento; `:` al principio es un
/// comentario (el servidor lo usa como latido); varias líneas `data:` se unen
/// con `\n`; un espacio tras los dos puntos se descarta. Un evento sin `data`
/// no se entrega.
library;

import 'dart:async';
import 'dart:convert';

/// Tope de un evento grande, que es también el de su línea `data:`: la foto de
/// descargas (`downloads.snapshot`) va entera en una sola línea y un lote
/// admite 10 000 filas de ~350-550 B (m19-realtime.md §2, «Tamaño»). Un tope
/// menor cortaba fotos legítimas y el servidor las reenviaba en bucle. Solo lo
/// tienen los eventos de [kSseLargeEventNames]. Los tres topes de este fichero
/// se miden en unidades UTF-16 (`String.length`), no en bytes.
const int kSseMaxEventLength = 32 * 1024 * 1024;

/// Tope de cualquier otro evento (también los desconocidos): ninguno legítimo
/// se acerca, y una línea sin fin solo puede ser un fallo o un abuso.
const int kSseMaxSmallEventLength = 64 * 1024;

/// Tope de las líneas que no son `data:` (`event:`, `id:`, `retry:`,
/// comentarios). El nombre del evento acaba en el registro, así que no puede
/// ser un volcado de la red.
const int kSseMaxFieldLineLength = 256;

/// Eventos que pueden llegar hasta [kSseMaxEventLength].
const Set<String> kSseLargeEventNames = <String>{
  'downloads.snapshot',
  'downloads.changed',
};

/// El flujo superó el tope que corresponde a su línea o a su evento. No lleva
/// el contenido: viene de la red y acabaría en un registro.
class SseLimitExceeded implements Exception {
  const SseLimitExceeded(this.limitName);

  final String limitName;

  @override
  String toString() => 'SseLimitExceeded($limitName)';
}

class SseMessage {
  const SseMessage({required this.event, required this.data, this.id});

  /// `message` cuando el servidor no manda `event:`.
  final String event;
  final String data;
  final String? id;
}

/// Convierte bytes en mensajes. [onActivity] se invoca por **cada trozo de
/// bytes** (también uno que solo trae un comentario), porque el vigilante de
/// silencio del canal cuenta cualquier señal de vida, no solo los eventos.
Stream<SseMessage> parseSse(
  Stream<List<int>> bytes, {
  void Function()? onActivity,
}) async* {
  String event = '';
  final StringBuffer data = StringBuffer();
  bool hasData = false;
  String? id;
  final StringBuffer pending = StringBuffer();
  // Si la línea abierta es `data:`; se decide una vez, al pasar del tope de las
  // demás líneas, para no copiar el búfer en cada trozo.
  bool? pendingIsData;
  bool previousEndedWithCarriageReturn = false;

  // El tipo se conoce por la línea `event:`. Si el `data:` llega antes, rige el
  // tope pequeño hasta conocerlo: el servidor manda `event:` primero.
  int dataLimit() => kSseLargeEventNames.contains(event)
      ? kSseMaxEventLength
      : kSseMaxSmallEventLength;

  void checkPending() {
    if (pending.length <= kSseMaxFieldLineLength) {
      return;
    }
    pendingIsData ??= pending.toString().startsWith('data:');
    final int limit = pendingIsData! ? dataLimit() : kSseMaxFieldLineLength;
    if (pending.length > limit) {
      throw const SseLimitExceeded('evento');
    }
  }

  SseMessage? flush() {
    final SseMessage? message = hasData
        ? SseMessage(
            event: event.isEmpty ? 'message' : event,
            data: data.toString(),
            id: id,
          )
        : null;
    event = '';
    data.clear();
    hasData = false;
    id = null;
    return message;
  }

  void applyLine(String line) {
    if (line.startsWith(':')) {
      return;
    }
    final int colon = line.indexOf(':');
    final String field = colon < 0 ? line : line.substring(0, colon);
    String value = colon < 0 ? '' : line.substring(colon + 1);
    if (value.startsWith(' ')) {
      value = value.substring(1);
    }
    switch (field) {
      case 'event':
        event = value;
      case 'data':
        if (data.length + value.length + 1 > dataLimit()) {
          throw const SseLimitExceeded('evento');
        }
        if (hasData) {
          data.write('\n');
        }
        data.write(value);
        hasData = true;
      case 'id':
        id = value;
    }
  }

  final Stream<List<int>> observed = bytes.map((List<int> raw) {
    onActivity?.call();
    return raw;
  });
  await for (final String chunk in utf8.decoder.bind(observed)) {
    if (chunk.isEmpty) {
      // No es dato: no debe borrar que el trozo anterior acabo en `\r`.
      continue;
    }
    if (!chunk.contains('\n') && !chunk.contains('\r')) {
      // Trozo de una línea todavía abierta: se acumula sin recorrer lo
      // anterior, o una línea de varios MiB costaría cuadrático.
      previousEndedWithCarriageReturn = false;
      pending.write(chunk);
      checkPending();
      continue;
    }
    String text = pending.toString() + chunk;
    pending.clear();
    pendingIsData = null;
    if (previousEndedWithCarriageReturn && text.startsWith('\n')) {
      text = text.substring(1);
    }
    previousEndedWithCarriageReturn = false;

    int start = 0;
    for (int i = 0; i < text.length; i++) {
      final String char = text[i];
      if (char != '\n' && char != '\r') {
        continue;
      }
      final int lineLimit = text.startsWith('data:', start)
          ? dataLimit()
          : kSseMaxFieldLineLength;
      if (i - start > lineLimit) {
        throw const SseLimitExceeded('evento');
      }
      final String line = text.substring(start, i);
      if (char == '\r') {
        if (i + 1 < text.length) {
          if (text[i + 1] == '\n') {
            i++;
          }
        } else {
          previousEndedWithCarriageReturn = true;
        }
      }
      start = i + 1;
      if (line.isEmpty) {
        final SseMessage? message = flush();
        if (message != null) {
          yield message;
        }
      } else {
        applyLine(line);
      }
    }
    pending.write(text.substring(start));
    checkPending();
  }
}
