import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';

import 'layout_resolver.dart';

/// Componentes nativos que se distribuyen con la app y de los que Flutter no
/// recoge la licencia por su cuenta: nombre que se muestra y assets cuyo
/// texto se muestra bajo ese nombre, en orden (aviso del componente primero,
/// luego los textos completos de sus licencias).
const Map<String, List<String>> _nativeLicenseAssets = <String, List<String>>{
  'libmpv': <String>[
    'assets/licenses/libmpv.txt',
    'assets/licenses/lgpl-2.1.txt',
  ],
  'FFmpeg': <String>[
    'assets/licenses/ffmpeg.txt',
    'assets/licenses/lgpl-3.0.txt',
    'assets/licenses/gpl-3.0.txt',
  ],
};

/// Plataforma en la que se distribuyen libmpv y FFmpeg (valor de
/// `LayoutResolver.platformName`). En Android la reproducción usa otro motor.
const String _nativeLicensesPlatform = 'windows';

const String _licenseSeparator =
    '\n\n--------------------------------------\n\n';

/// Añade al registro de licencias los componentes nativos de
/// [_nativeLicenseAssets], solo si [platformName] es la plataforma que los
/// distribuye. [platformName] permite probar cada plataforma desde una misma
/// máquina; por defecto se usa la real. Los textos se leen de los assets solo
/// cuando se abre la página de licencias.
void registerNativeLicenses({String? platformName}) {
  final String platform = platformName ?? LayoutResolver.platformName();
  if (platform != _nativeLicensesPlatform) {
    return;
  }
  _nativeLicenseAssets.forEach((String packageName, List<String> assetPaths) {
    LicenseRegistry.addLicense(() async* {
      final List<String> texts = <String>[
        for (final String assetPath in assetPaths)
          await rootBundle.loadString(assetPath),
      ];
      yield LicenseEntryWithLineBreaks(<String>[
        packageName,
      ], texts.join(_licenseSeparator));
    });
  });
}
