/// Costura para abrir la hoja de compartir del sistema con el enlace de una
/// invitación (ADR-0041). Las pruebas la sustituyen: ninguna toca el plugin.
///
/// Se comparte solo el texto del enlace; ni el código ni el rol.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:share_plus/share_plus.dart';

/// Abre la hoja de compartir con [text]. Cerrarla sin elegir no es un fallo y
/// no se distingue de compartir; solo una excepción llega a quien llama.
typedef LinkSharer = Future<void> Function(String text);

Future<void> _shareWithSystemSheet(String text) async {
  await SharePlus.instance.share(ShareParams(text: text));
}

final Provider<LinkSharer> linkSharerProvider = Provider<LinkSharer>(
  (Ref ref) => _shareWithSystemSheet,
);
