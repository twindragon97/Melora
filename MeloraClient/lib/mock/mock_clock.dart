/// Reloj fijo para que todo el mock sea determinista (`m0-client-architecture.md`
/// §7). Ninguna fecha del mock se construye contra `DateTime.now()`: todas
/// se derivan de [MockClock.now] o de uno de sus helpers relativos.
///
/// El instante `2026-09-16T09:41:00Z` no es arbitrario: explica también el
/// "9:41" de la barra de estado del prototipo (`ui-map.md`).
library;

abstract final class MockClock {
  MockClock._();

  /// Instante fijo que representa "ahora" en todo el mock.
  static final DateTime now = DateTime.utc(2026, 9, 16, 9, 41);

  static DateTime daysAgo(int days) => now.subtract(Duration(days: days));

  static DateTime daysFromNow(int days) => now.add(Duration(days: days));

  static DateTime hoursAgo(int hours) => now.subtract(Duration(hours: hours));

  static DateTime hoursFromNow(int hours) => now.add(Duration(hours: hours));

  static DateTime minutesAgo(int minutes) =>
      now.subtract(Duration(minutes: minutes));
}
