// Doble de `RecentSearchesController` para las pruebas de pantalla (M7 C9):
// arranca con la lista dada, sin sesion ni red, y anota lo que la pantalla le
// pide. `record` es el punto donde acaba `recordCurrentSearch`, asi que anotarlo
// prueba tambien la regla de «cuando se graba».

import 'package:melora_client/data/api/recent_searches_repository.dart';
import 'package:melora_client/state/recent_searches_controller.dart';

class StubRecentSearchesController extends RecentSearchesController {
  StubRecentSearchesController([this._initial = const <RecentSearch>[]]);

  final List<RecentSearch> _initial;
  final List<String> recorded = <String>[];
  final List<String> removed = <String>[];
  int clearCalls = 0;

  @override
  RecentSearchesState build() => RecentSearchesState(items: _initial);

  @override
  Future<void> record(String rawQuery) async => recorded.add(rawQuery.trim());

  @override
  Future<void> remove(String id) async => removed.add(id);

  @override
  Future<void> clear() async => clearCalls++;
}
