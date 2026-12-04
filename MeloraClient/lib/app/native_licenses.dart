import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';

/// Componentes nativos que se distribuyen con la app y de los que Flutter no
/// recoge la licencia por su cuenta: nombre que se muestra y asset con el texto.
const Map<String, String> _nativeLicenseAssets = <String, String>{
  'libmpv': 'assets/licenses/libmpv.txt',
  'FFmpeg': 'assets/licenses/ffmpeg.txt',
};

/// Añade al registro de licencias los componentes nativos de
/// [_nativeLicenseAssets]. El texto se lee del asset solo cuando se abre la
/// página de licencias.
void registerNativeLicenses() {
  _nativeLicenseAssets.forEach((String packageName, String assetPath) {
    LicenseRegistry.addLicense(() async* {
      final String text = await rootBundle.loadString(assetPath);
      yield LicenseEntryWithLineBreaks(<String>[packageName], text);
    });
  });
}
