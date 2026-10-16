/// Entrada del historial real (M8 C5, `m8-library.md` §2.4.1) y su
/// agrupación por día local.
///
/// Sin dependencias de red ni de Riverpod: la agrupación es una función pura
/// con el reloj y la zona inyectados, para poder probar «ayer a las 23:30 en
/// UTC+2» sin depender de la zona de la máquina que corre las pruebas.
library;

import 'track_list.dart';

/// Una escucha del historial. Una pista escuchada dos veces sale dos veces.
class HistoryEntry {
  const HistoryEntry({
    required this.listenId,
    required this.playedAt,
    required this.item,
    this.contextKind,
    this.contextId,
  });

  final String listenId;

  /// Instante de la escucha, en UTC tal y como lo manda el servidor.
  final DateTime playedAt;

  /// Fila común de pista: se toca y suena, o sigue D-09 si ya no hay audio.
  final TrackListItem item;

  /// De dónde se escuchó (`album`, `playlist`, `other`...), si el servidor lo
  /// dice. Sirve para reproducir con el mismo contexto.
  final String? contextKind;
  final String? contextId;
}

enum HistoryGroupKind { today, yesterday, earlierThisWeek, date }

class HistoryGroup {
  const HistoryGroup({
    required this.kind,
    required this.day,
    required this.entries,
  });

  final HistoryGroupKind kind;

  /// Día local del grupo como fecha de calendario (año, mes y día; resto a
  /// cero, en UTC por convención). Para `earlierThisWeek`, que abarca varios
  /// días, es el del primer elemento. La cabecera con fecha de `date` la
  /// formatea la pantalla.
  final DateTime day;
  final List<HistoryEntry> entries;
}

/// Agrupa [entries] (ya ordenadas de más reciente a más antigua) por **día
/// local del cliente** (§2.4.1).
///
/// - [now] y [toLocal] se inyectan: [toLocal] convierte un instante a la hora
///   de pared del usuario (por defecto `DateTime.toLocal`).
/// - Today y Yesterday son los dos días de calendario locales más recientes;
///   **Earlier this week** es lo anterior de la misma semana de calendario
///   (lunes a domingo); lo previo a esta semana va **un grupo por día**.
///   La spec no define «semana»: semana de calendario es decisión propia.
/// - Los grupos salen en el orden de entrada y se conserva el orden dentro de
///   cada uno.
List<HistoryGroup> groupHistoryByLocalDay(
  List<HistoryEntry> entries, {
  required DateTime now,
  DateTime Function(DateTime instant)? toLocal,
}) {
  final DateTime Function(DateTime) convert =
      toLocal ?? (DateTime instant) => instant.toLocal();
  final DateTime today = _calendarDay(convert(now));
  final DateTime yesterday = DateTime.utc(
    today.year,
    today.month,
    today.day - 1,
  );
  final DateTime weekStart = DateTime.utc(
    today.year,
    today.month,
    today.day - (today.weekday - DateTime.monday),
  );

  final List<HistoryGroup> groups = <HistoryGroup>[];
  for (final HistoryEntry entry in entries) {
    final DateTime day = _calendarDay(convert(entry.playedAt));
    final HistoryGroupKind kind;
    if (day == today) {
      kind = HistoryGroupKind.today;
    } else if (day == yesterday) {
      kind = HistoryGroupKind.yesterday;
    } else if (!day.isBefore(weekStart) && day.isBefore(today)) {
      kind = HistoryGroupKind.earlierThisWeek;
    } else {
      kind = HistoryGroupKind.date;
    }
    final bool continuesLast =
        groups.isNotEmpty &&
        groups.last.kind == kind &&
        (kind != HistoryGroupKind.date || groups.last.day == day);
    if (continuesLast) {
      groups.last.entries.add(entry);
    } else {
      groups.add(
        HistoryGroup(kind: kind, day: day, entries: <HistoryEntry>[entry]),
      );
    }
  }
  return groups;
}

DateTime _calendarDay(DateTime local) =>
    DateTime.utc(local.year, local.month, local.day);
