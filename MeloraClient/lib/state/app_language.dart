/// Idioma de la app que se manda al servidor en las peticiones que dependen
/// de él (la página externa de artista, con su descripción).
///
/// Devuelve un valor fijo (`en`) y no sigue el selector de idioma de Settings.
/// Si pasara a leer esa preferencia, las páginas que lo observan se pedirían
/// de nuevo solas.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

/// Código `xx` o `xx-XX` (el servidor lo valida contra su lista blanca).
final appLanguageProvider = Provider<String>((Ref ref) => 'en');
