/// Idioma de la app que se manda al servidor en las peticiones que dependen
/// de él (hoy, la descripción del artista, M10 v2 C6).
///
/// Settings → Appearance tiene el selector deshabilitado: el único idioma es
/// inglés. Cuando exista otro, este proveedor pasa a leer esa preferencia y
/// las páginas que lo observan se piden de nuevo solas.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

/// Código `xx` o `xx-XX` (el servidor lo valida contra su lista blanca).
final appLanguageProvider = Provider<String>((Ref ref) => 'en');
