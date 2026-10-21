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

/// Tope de un evento, que es también el de una línea: la foto de descargas
/// (`downloads.snapshot`) va entera en una sola línea `data:` y un lote admite
/// 10 000 filas de ~350-550 B (m19-realtime.md §2, «Tamaño»). Un tope menor
/// cortaba fotos legítimas y el servidor las reenviaba en bucle. Una línea o un
/// evento sin fin solo puede ser un fallo o un abuso, y `pending` crecería sin
/// límite.
const int kSseMaxEventLength = 32 * 1024 * 1024;

/// El flujo superó [kSseMaxEventLength]. No lleva el contenido: viene de la red
/// y acabaría en un registro.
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
  bool previousEndedWithCarriageReturn = false;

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
        if (data.length + value.length + 1 > kSseMaxEventLength) {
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
      if (pending.length > kSseMaxEventLength) {
        throw const SseLimitExceeded('evento');
      }
      continue;
    }
    String text = pending.toString() + chunk;
    pending.clear();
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
      if (i - start > kSseMaxEventLength) {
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
    if (pending.length > kSseMaxEventLength) {
      throw const SseLimitExceeded('evento');
    }
  }
}
