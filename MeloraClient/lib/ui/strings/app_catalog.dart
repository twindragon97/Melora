/// Idioma activo y tablas de traducción detrás de [AppStrings] (ADR-0045).
///
/// Las cadenas se siguen escribiendo `AppStrings.actionPlay`; lo que cambia es
/// que una cadena traducible se resuelve aquí en cada lectura. El texto
/// inglés es la clave y el valor por omisión: una cadena sin entrada en la tabla
/// del idioma activo se ve en inglés, nunca vacía.
///
/// Solo `LocaleScope` escribe el idioma activo (ADR-0045, riesgo 3).
library;

import 'package:flutter/foundation.dart';

import 'spanish.dart';

enum AppLocale { english, spanish }

abstract final class AppCatalog {
  static AppLocale _active = AppLocale.english;

  static Map<String, String> _spanish = spanishTable;

  static AppLocale get active => _active;

  /// Solo [activate] escribe el idioma, y solo lo llaman `LocaleScope` y el
  /// ayudante de pruebas que lo repone.
  static void activate(AppLocale locale) => _active = locale;

  @visibleForTesting
  static void replaceSpanish(Map<String, String> table) => _spanish = table;

  /// Separador entre la cadena inglesa y su contexto en la clave compuesta de
  /// la tabla (`'Failed@@count'`). Sin llaves, para no confundirse con un
  /// marcador `{…}`, y `@@` no aparece en ningún texto inglés de la interfaz.
  static const String contextSeparator = '@@';

  /// El texto de [english] en el idioma activo.
  ///
  /// [context] distingue usos de la misma cadena inglesa que en español piden
  /// traducciones distintas (un estado de fila, «Falló», frente al rótulo de
  /// un recuento, «Fallidas»). En inglés se ignora: devuelve siempre [english]
  /// pelado. En español busca `english + contextSeparator + context`. Debe ser
  /// un literal de cadena: `translation_keys_match_test.dart` lo lee del código.
  static String of(String english, {String? context}) => switch (_active) {
    AppLocale.english => english,
    AppLocale.spanish =>
      _spanish[context == null ? english : '$english$contextSeparator$context'] ??
          english,
  };

  static final RegExp _placeholder = RegExp(r'\{(\w+)\}');

  /// Rellena los marcadores `{nombre}` de [template] en UNA sola pasada
  /// (ADR-0045, adenda). Encadenar `replaceAll` reexamina el texto ya
  /// insertado: un nombre visible que valga `{target}` se reescribiría con el
  /// siguiente valor. Un marcador sin entrada en [values] queda literal y el
  /// texto insertado no se vuelve a examinar.
  static String fill(String template, Map<String, String> values) =>
      template.replaceAllMapped(
        _placeholder,
        (match) => values[match.group(1)] ?? match.group(0)!,
      );
}
