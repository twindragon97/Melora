/// Texto de búsqueda de escritorio.
///
/// En escritorio la caja de búsqueda vive en la barra de título del shell y
/// los resultados en la pantalla de búsqueda (M:L32-39 del prototipo de
/// escritorio); este controlador es lo que comparten. El móvil lleva la caja
/// dentro de su propia pantalla y no lo necesita.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

class SearchQueryController extends Notifier<String> {
  @override
  String build() => '';

  void set(String query) => state = query;

  void clear() => state = '';
}

final NotifierProvider<SearchQueryController, String>
searchQueryControllerProvider = NotifierProvider<SearchQueryController, String>(
  SearchQueryController.new,
);
