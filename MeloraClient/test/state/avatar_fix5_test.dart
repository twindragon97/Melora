// M24a-1b fix 5: la vista previa no se aplasta, el selector borra la copia en la
// carpeta de caché real de la app (path_provider) y la foto no reintenta un 4xx.
library;

import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/data/api/profile_repository.dart';
import 'package:melora_client/state/avatar_picker.dart';
import 'package:melora_client/ui/user_avatar.dart';
// ignore: depend_on_referenced_packages
import 'package:path_provider_platform_interface/path_provider_platform_interface.dart';
// ignore: depend_on_referenced_packages
import 'package:plugin_platform_interface/plugin_platform_interface.dart';

final Uint8List _png = base64Decode(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA'
  '60e6kgAAAABJRU5ErkJggg==',
);

class _FakePathProvider extends PathProviderPlatform
    with MockPlatformInterfaceMixin {
  _FakePathProvider(this.temporary);

  final String temporary;

  @override
  Future<String?> getTemporaryPath() async => temporary;
}

void main() {
  testWidgets('la foto elegida fija una sola dimensión de caché', (
    WidgetTester tester,
  ) async {
    await tester.pumpWidget(
      MaterialApp(
        home: UserAvatar(name: 'A', imageBytes: _png),
      ),
    );

    final Image image = tester.widget<Image>(find.byType(Image));
    final ResizeImage resized = image.image as ResizeImage;
    // Con ancho y alto a la vez Flutter ignora la proporción y cover no recorta.
    expect(resized.width, isNotNull);
    expect(resized.height, isNull);
  });

  test('el selector móvil usa la carpeta temporal de path_provider', () async {
    PathProviderPlatform.instance = _FakePathProvider('/data/user/0/app/cache');
    final ProviderContainer container = ProviderContainer(
      overrides: [
        platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
      ],
    );
    addTearDown(container.dispose);

    final ImagePickerAvatarPicker picker =
        container.read(avatarPickerProvider) as ImagePickerAvatarPicker;

    expect(await picker.appDirectories(), <String>['/data/user/0/app/cache']);
  });

  test('el selector de escritorio no tiene carpetas que borrar', () async {
    PathProviderPlatform.instance = _FakePathProvider('/tmp/x');
    final ProviderContainer container = ProviderContainer(
      overrides: [
        platformOverrideProvider.overrideWithValue(MeloraShell.desktop),
      ],
    );
    addTearDown(container.dispose);

    final ImagePickerAvatarPicker picker =
        container.read(avatarPickerProvider) as ImagePickerAvatarPicker;

    expect(await picker.appDirectories(), isEmpty);
  });

  group('ownAvatarRetry', () {
    DioException status(int code) => DioException(
      requestOptions: RequestOptions(),
      response: Response<void>(
        requestOptions: RequestOptions(),
        statusCode: code,
      ),
    );

    test('un 4xx no se reintenta', () {
      expect(ownAvatarRetry(0, status(401)), isNull);
      expect(ownAvatarRetry(0, status(429)), isNull);
    });

    test('un 5xx o un fallo de red se reintentan con retroceso', () {
      expect(ownAvatarRetry(0, status(503)), isNotNull);
      expect(
        ownAvatarRetry(0, DioException(requestOptions: RequestOptions())),
        isNotNull,
      );
      expect(
        ownAvatarRetry(3, status(500))! > ownAvatarRetry(0, status(500))!,
        isTrue,
      );
    });

    test('tiene tope', () {
      expect(ownAvatarRetry(10, status(500)), isNull);
    });
  });
}
