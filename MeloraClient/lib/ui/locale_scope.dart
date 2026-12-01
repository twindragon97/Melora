/// Ámbito raíz del idioma (ADR-0045): fija el idioma activo de [AppCatalog] a
/// partir del que resuelve `MaterialApp` —el forzado por el usuario o, si no
/// hay ninguno, el del sistema— y repinta lo ya construido cuando cambia.
///
/// Mismo patrón y mismo motivo que `ThemeScope`: el catálogo es estado global
/// y no avisa a nadie, y un subárbol `const` se salta la reconstrucción. Es el
/// **único** que escribe el idioma activo.
library;

import 'package:flutter/widgets.dart';

import 'mark_descendants_dirty.dart';
import 'strings/app_catalog.dart';

/// Locales que la app sabe hablar; el primero es el de reserva.
const List<Locale> supportedAppLocales = <Locale>[Locale('en'), Locale('es')];

/// El idioma de la app para [locale]; lo desconocido cae al inglés.
AppLocale appLocaleFor(Locale locale) =>
    locale.languageCode == 'es' ? AppLocale.spanish : AppLocale.english;

class LocaleScope extends StatelessWidget {
  const LocaleScope({required this.child, super.key});

  final Widget child;

  @override
  Widget build(BuildContext context) {
    // Depender de `Localizations` es lo que hace reconstruir este ámbito cuando
    // cambia el idioma del sistema o el forzado.
    final AppLocale locale = appLocaleFor(Localizations.localeOf(context));
    if (locale != AppCatalog.active) {
      AppCatalog.activate(locale);
      markDescendantsDirty(context as Element);
    }
    return child;
  }
}
