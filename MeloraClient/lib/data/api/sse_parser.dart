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
  String pending = '';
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
    String text = pending + chunk;
    pending = '';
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
    pending = text.substring(start);
  }
}
