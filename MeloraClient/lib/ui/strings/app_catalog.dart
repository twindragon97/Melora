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

enum AppLocale { english, spanish }

abstract final class AppCatalog {
  static AppLocale _active = AppLocale.english;

  /// De momento vacía: el catálogo español es el inglés hasta la pieza de
  /// traducciones (M30 A2b-traducción).
  static Map<String, String> _spanish = const <String, String>{};

  static AppLocale get active => _active;

  /// Solo [activate] escribe el idioma, y solo lo llaman `LocaleScope` y el
  /// ayudante de pruebas que lo repone.
  static void activate(AppLocale locale) => _active = locale;

  @visibleForTesting
  static void replaceSpanish(Map<String, String> table) => _spanish = table;

  /// El texto de [english] en el idioma activo.
  static String of(String english) => switch (_active) {
    AppLocale.english => english,
    AppLocale.spanish => _spanish[english] ?? english,
  };
}
