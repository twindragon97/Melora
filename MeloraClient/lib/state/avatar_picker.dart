/// Costura para elegir la foto de perfil (ADR-0040). Las pruebas la
/// sustituyen: ninguna toca el plugin real.
///
/// Solo galería: la cámara pediría un permiso nuevo en el manifiesto de
/// Android. En Windows `image_picker` abre el diálogo de ficheros.
library;

import 'dart:io';
import 'dart:typed_data';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:image_picker/image_picker.dart';
import 'package:path_provider/path_provider.dart';

import '../app/layout_resolver.dart';
import '../app/theme/melora_shell.dart';

/// Tope de tamaño de la foto de perfil que acepta el servidor.
const int kMaxAvatarBytes = 2 * 1024 * 1024;

abstract class AvatarPicker {
  /// Los bytes de la imagen elegida, o `null` si el usuario canceló. Lanza
  /// [AvatarFileTooLarge] si el fichero supera [kMaxAvatarBytes].
  Future<Uint8List?> pick();
}

/// El fichero elegido pesa más de [kMaxAvatarBytes]; no se leyó.
class AvatarFileTooLarge implements Exception {
  const AvatarFileTooLarge();
}

class ImagePickerAvatarPicker implements AvatarPicker {
  const ImagePickerAvatarPicker({required this.isMobile});

  /// Solo en móvil `image_picker` deja una copia en la caché de la app; en
  /// escritorio el fichero es el original del usuario y nunca se borra. Se
  /// recibe en vez de consultar la plataforma: `LayoutResolver` es el único
  /// que lo hace (layout_resolver_test).
  final bool isMobile;

  @override
  Future<Uint8List?> pick() async {
    // Sin metadatos completos: en Android evita pedir el EXIF (con la
    // ubicación) que esta foto no necesita.
    final XFile? file = await ImagePicker().pickImage(
      source: ImageSource.gallery,
      requestFullMetadata: false,
    );
    if (file == null) {
      return null;
    }
    return readPickedAvatar(file, appDirectories: await appDirectories());
  }

  /// Carpetas de la app donde `image_picker` deja sus copias. En Android es
  /// `getCacheDir()`, que `path_provider` devuelve como temporal; no vale
  /// `Directory.systemTemp`, que en Android apunta a `code_cache`, otra
  /// carpeta. Vacío en escritorio: allí el fichero es el original del usuario.
  Future<List<String>> appDirectories() async {
    if (!isMobile) {
      return const <String>[];
    }
    return <String>[(await getTemporaryDirectory()).path];
  }
}

/// Lee la foto elegida, rechazando por tamaño **antes** de leerla, y borra el
/// fichero si es una copia dentro de [appDirectories] (en Android `image_picker`
/// copia la imagen a la caché de la app y nadie la borra). Un fichero fuera de
/// esas carpetas -- en Windows, el original del usuario -- no se toca jamás.
Future<Uint8List?> readPickedAvatar(
  XFile file, {
  required Iterable<String> appDirectories,
}) async {
  try {
    if (await file.length() > kMaxAvatarBytes) {
      throw const AvatarFileTooLarge();
    }
    return await file.readAsBytes();
  } finally {
    if (_isInside(file.path, appDirectories)) {
      try {
        await File(file.path).delete();
      } on FileSystemException {
        // Una copia que no se pudo borrar sólo ocupa caché; no debe tapar el
        // resultado de la lectura.
      }
    }
  }
}

bool _isInside(String filePath, Iterable<String> directories) {
  final String file = Uri.file(filePath).normalizePath().path;
  for (final String directory in directories) {
    final String base = Uri.directory(directory).normalizePath().path;
    if (file.startsWith(base) && file.length > base.length) {
      return true;
    }
  }
  return false;
}

final Provider<AvatarPicker> avatarPickerProvider = Provider<AvatarPicker>(
  (Ref ref) => ImagePickerAvatarPicker(
    isMobile: ref.watch(meloraShellProvider) == MeloraShell.mobile,
  ),
);
