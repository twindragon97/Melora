/// Abrir un enlace de Last.fm en el navegador del sistema (ADR-0033 punto 11).
///
/// Nunca un WebView: la autorización se hace en el navegador del usuario, con
/// su sesión de Last.fm, y Melora no ve nada de ella.
library;

import 'package:flutter/services.dart' show PlatformException;
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:url_launcher/url_launcher.dart';

/// Único origen que se abre. Lleva la barra final a propósito: sin ella
/// `https://www.last.fm.example.com/` también empezaría igual.
const String lastFmUrlPrefix = 'https://www.last.fm/';

/// Si [url] puede abrirse. Se aplica aunque el enlace venga del servidor: un
/// servidor comprometido o mal configurado no debe llevar al usuario a otro
/// sitio con la apariencia de Last.fm.
bool isLastFmUrl(String url) =>
    url.startsWith(lastFmUrlPrefix) && Uri.tryParse(url)?.host == 'www.last.fm';

/// Abre [url] fuera de la app. `false` si el sistema no pudo abrirla.
typedef SystemBrowserLauncher = Future<bool> Function(Uri url);

Future<bool> launchInSystemBrowser(Uri url) async {
  try {
    return await launchUrl(url, mode: LaunchMode.externalApplication);
  } on PlatformException {
    // Sin navegador instalado o sin permiso: el usuario recibe el aviso de
    // «no se pudo abrir» y puede copiar el enlace.
    return false;
  }
}

final Provider<SystemBrowserLauncher> systemBrowserLauncherProvider =
    Provider<SystemBrowserLauncher>((Ref ref) => launchInSystemBrowser);
