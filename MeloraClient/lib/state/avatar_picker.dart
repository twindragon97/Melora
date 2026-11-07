/// Costura para elegir la foto de perfil (ADR-0040). Las pruebas la
/// sustituyen: ninguna toca el plugin real.
///
/// Solo galería: la cámara pediría un permiso nuevo en el manifiesto de
/// Android. En Windows `image_picker` abre el diálogo de ficheros.
library;

import 'dart:typed_data';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:image_picker/image_picker.dart';

abstract class AvatarPicker {
  /// Los bytes de la imagen elegida, o `null` si el usuario canceló.
  Future<Uint8List?> pick();
}

class ImagePickerAvatarPicker implements AvatarPicker {
  const ImagePickerAvatarPicker();

  @override
  Future<Uint8List?> pick() async {
    final XFile? file = await ImagePicker().pickImage(
      source: ImageSource.gallery,
    );
    return file?.readAsBytes();
  }
}

final Provider<AvatarPicker> avatarPickerProvider = Provider<AvatarPicker>(
  (Ref ref) => const ImagePickerAvatarPicker(),
);
