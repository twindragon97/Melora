import 'package:flutter_riverpod/flutter_riverpod.dart';

/// Historial de navegación de escritorio: una lista de ubicaciones y un
/// índice dentro de ella, igual que el historial de un navegador.
class DesktopHistoryState {
  const DesktopHistoryState({required this.entries, required this.index});

  final List<String> entries;
  final int index;

  String? get current => entries.isEmpty ? null : entries[index];
  bool get canGoBack => index > 0;
  bool get canGoForward => entries.isNotEmpty && index < entries.length - 1;
}

/// Notifier del historial. [recordLocation] se llama cada vez que
/// `DesktopShell` recibe una ubicación nueva de `go_router` (venga de un
/// enlace del sidebar, de una pantalla o de un deep link);
/// [back]/[forward] mueven el índice sin volver a registrar la ubicación a
/// la que se llega, para no confundir "ir hacia atrás" con "navegar a un
/// sitio nuevo" (lo que rompería la pila de "adelante").
class DesktopHistoryController extends Notifier<DesktopHistoryState> {
  bool _suppressNextRecord = false;

  @override
  DesktopHistoryState build() {
    // `invalidate` reutiliza esta misma instancia: sin esto, un Atrás pulsado
    // justo antes de cerrar sesión se tragaría la primera ubicación del
    // siguiente usuario.
    _suppressNextRecord = false;
    return const DesktopHistoryState(entries: <String>[], index: -1);
  }

  void recordLocation(String location) {
    if (_suppressNextRecord) {
      _suppressNextRecord = false;
      return;
    }
    if (state.current == location) {
      return;
    }
    final List<String> truncated = state.index >= 0
        ? state.entries.sublist(0, state.index + 1)
        : const <String>[];
    state = DesktopHistoryState(
      entries: <String>[...truncated, location],
      index: truncated.length,
    );
  }

  /// Una redirección (`context.replace`) sustituye la entrada actual en vez de
  /// añadir otra: así Atrás no cae en la página de paso, que volvería a saltar
  /// y dejaría el historial atascado. Al cambiar la entrada antes del
  /// `replace`, el [recordLocation] posterior ve que ya es la actual y no hace
  /// nada. Sin historial (móvil, donde no se usa) no hace nada.
  void replaceCurrent(String location) {
    if (state.index < 0) {
      return;
    }
    final List<String> entries = <String>[...state.entries];
    if (state.index > 0 && entries[state.index - 1] == location) {
      // La entrada anterior ya es el destino: sustituir dejaría [.., X, X], y
      // el primer Atrás no se vería y dejaría pendiente la supresión del
      // registro, tragándose la siguiente navegación real.
      entries.removeAt(state.index);
      state = DesktopHistoryState(entries: entries, index: state.index - 1);
      return;
    }
    entries[state.index] = location;
    state = DesktopHistoryState(entries: entries, index: state.index);
  }

  String? back() {
    if (!state.canGoBack) {
      return null;
    }
    _suppressNextRecord = true;
    state = DesktopHistoryState(entries: state.entries, index: state.index - 1);
    return state.current;
  }

  String? forward() {
    if (!state.canGoForward) {
      return null;
    }
    _suppressNextRecord = true;
    state = DesktopHistoryState(entries: state.entries, index: state.index + 1);
    return state.current;
  }
}

final NotifierProvider<DesktopHistoryController, DesktopHistoryState>
desktopHistoryProvider =
    NotifierProvider<DesktopHistoryController, DesktopHistoryState>(
      DesktopHistoryController.new,
    );
