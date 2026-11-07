// M24a-1b fix 3: la foto propia no sobrevive a la sesión, un fallo pasajero no
// se cachea como «sin foto», el selector no lee lo que va a rechazar ni borra
// lo que no es suyo, y los setters de sesión ignoran al usuario que ya no es.
library;

import 'dart:io';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:image_picker/image_picker.dart';
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/data/api/handshake_repository.dart';
import 'package:melora_client/data/api/profile_repository.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/state/avatar_picker.dart';
import 'package:melora_client/state/own_avatar.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';

import '../support/fake_auth_repository.dart';
import '../support/fake_handshake_repository.dart';
import '../support/fake_token_store.dart';

class _FakeProfileRepository extends ProfileRepository {
  _FakeProfileRepository(this._responses) : super(Dio());

  /// Una entrada por llamada; la última se repite. Un `Object` que no sea
  /// `Uint8List?` se lanza.
  final List<Object?> _responses;
  int calls = 0;

  @override
  Future<Uint8List?> fetchAvatar({required String baseUrl}) async {
    final Object? next =
        _responses[calls < _responses.length ? calls : _responses.length - 1];
    calls++;
    if (next is Uint8List?) {
      return next;
    }
    throw next;
  }
}

class _SpyFile extends XFile {
  _SpyFile(super.path, this.size);

  final int size;
  int reads = 0;

  @override
  Future<int> length() async => size;

  @override
  Future<Uint8List> readAsBytes() async {
    reads++;
    return Uint8List(1);
  }
}

DioException _http(int status) => DioException(
  requestOptions: RequestOptions(path: '/me/avatar'),
  response: Response<dynamic>(
    requestOptions: RequestOptions(path: '/me/avatar'),
    statusCode: status,
  ),
  type: DioExceptionType.badResponse,
);

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('sesión y foto propia', () {
    late ProviderContainer container;
    late _FakeProfileRepository repository;

    Future<void> build(List<Object?> responses) async {
      repository = _FakeProfileRepository(responses);
      container = ProviderContainer(
        overrides: [
          playbackSchedulerProvider.overrideWithValue((_, _) {}),
          toastSchedulerProvider.overrideWithValue((_, _) {}),
          handshakeRepositoryProvider.overrideWithValue(
            FakeHandshakeRepository(alwaysSucceedingHandshakeHandler),
          ),
          authRepositoryProvider.overrideWithValue(
            alwaysSucceedingAuthRepository(),
          ),
          tokenStoreProvider.overrideWithValue(FakeTokenStore()),
          profileRepositoryProvider.overrideWithValue(repository),
        ],
      );
      addTearDown(container.dispose);
      final SessionController session = container.read(
        sessionControllerProvider.notifier,
      );
      await session.connect('https://melora.test');
      await session.signIn(
        username: 'joel',
        password: 'irrelevant-password',
        rememberDevice: true,
      );
    }

    test(
      'cerrar sesión descarta los bytes: la misma versión se vuelve a pedir',
      () async {
        final Uint8List first = Uint8List.fromList(<int>[1]);
        final Uint8List second = Uint8List.fromList(<int>[2]);
        await build(<Object?>[first, second]);
        // Una escucha viva, como la del avatar en pantalla.
        container.listen(ownAvatarBytesProvider('v1'), (_, _) {});
        expect(
          await container.read(ownAvatarBytesProvider('v1').future),
          first,
        );

        await container.read(sessionControllerProvider.notifier).signOut();

        expect(
          await container.read(ownAvatarBytesProvider('v1').future),
          second,
        );
        expect(repository.calls, 2);
      },
    );

    test(
      'un 503 pasajero no se cachea: tras el reintento aparece la foto',
      () async {
        final Uint8List photo = Uint8List.fromList(<int>[7, 7]);
        await build(<Object?>[_http(503), photo]);
        container.listen(ownAvatarBytesProvider('v1'), (_, _) {});

        await Future<void>.delayed(const Duration(milliseconds: 50));
        expect(container.read(ownAvatarBytesProvider('v1')).hasError, isTrue);
        expect(container.read(ownAvatarBytesProvider('v1')).value, isNull);

        // Reintento por defecto de Riverpod 3: primer intento a los 200 ms.
        await Future<void>.delayed(const Duration(milliseconds: 500));

        expect(container.read(ownAvatarBytesProvider('v1')).value, photo);
      },
    );

    test('un 404 es «sin foto», no un error', () async {
      await build(<Object?>[null]);
      expect(await container.read(ownAvatarBytesProvider('v1').future), isNull);
    });

    test('fetchAvatar: 404 es null y un 503 se propaga', () async {
      final Dio dio404 = Dio()..httpClientAdapter = _StatusAdapter(404);
      final Dio dio503 = Dio()..httpClientAdapter = _StatusAdapter(503);
      expect(
        await ProfileRepository(dio404).fetchAvatar(baseUrl: 'http://x'),
        isNull,
      );
      await expectLater(
        ProfileRepository(dio503).fetchAvatar(baseUrl: 'http://x'),
        throwsA(isA<DioException>()),
      );
    });

    test('un setter con el id de otro usuario se ignora', () async {
      await build(<Object?>[null]);
      final SessionController session = container.read(
        sessionControllerProvider.notifier,
      );
      final String id = container.read(sessionControllerProvider).user!.id;
      final String before = container
          .read(sessionControllerProvider)
          .user!
          .displayName;

      session
        ..setDisplayName('Intruso', userId: 'otro')
        ..setAvatarVersion('v9', userId: 'otro')
        ..setEmail('x@y.z', userId: 'otro');
      final user = container.read(sessionControllerProvider).user!;
      expect(user.displayName, before);
      expect(user.avatarVersion, isNot('v9'));
      expect(user.email, isNot('x@y.z'));

      session
        ..setDisplayName('Propio', userId: id)
        ..setAvatarVersion('v9', userId: id)
        ..setEmail('x@y.z', userId: id);
      final updated = container.read(sessionControllerProvider).user!;
      expect(updated.displayName, 'Propio');
      expect(updated.avatarVersion, 'v9');
      expect(updated.email, 'x@y.z');
    });
  });

  group('readPickedAvatar', () {
    late Directory appDir;
    late Directory outsideDir;

    setUp(() async {
      appDir = await Directory.systemTemp.createTemp('avatar_app_');
      outsideDir = await Directory.systemTemp.createTemp('avatar_out_');
      addTearDown(() async {
        await appDir.delete(recursive: true);
        await outsideDir.delete(recursive: true);
      });
    });

    test('más de 2 MiB se rechaza sin leer los bytes', () async {
      final File real = await File(
        '${appDir.path}/big.jpg',
      ).writeAsBytes(<int>[1]);
      final _SpyFile file = _SpyFile(real.path, kMaxAvatarBytes + 1);

      await expectLater(
        readPickedAvatar(file, appDirectories: <String>[appDir.path]),
        throwsA(isA<AvatarFileTooLarge>()),
      );
      expect(file.reads, 0);
      // También se borra la copia rechazada.
      expect(real.existsSync(), isFalse);
    });

    test(
      'la copia dentro del directorio de la app se borra tras leerla',
      () async {
        final File real = await File(
          '${appDir.path}/copy.jpg',
        ).writeAsBytes(<int>[1, 2]);

        final Uint8List? bytes = await readPickedAvatar(
          XFile(real.path),
          appDirectories: <String>[appDir.path],
        );

        expect(bytes, <int>[1, 2]);
        expect(real.existsSync(), isFalse);
      },
    );

    test('un fichero fuera del directorio de la app no se borra', () async {
      final File real = await File(
        '${outsideDir.path}/mine.jpg',
      ).writeAsBytes(<int>[1, 2]);

      final Uint8List? bytes = await readPickedAvatar(
        XFile(real.path),
        appDirectories: <String>[appDir.path],
      );

      expect(bytes, <int>[1, 2]);
      expect(real.existsSync(), isTrue);
    });

    test('un .. no engaña a la comprobación de directorio', () async {
      final File real = await File(
        '${outsideDir.path}/mine.jpg',
      ).writeAsBytes(<int>[1]);
      final String sneaky =
          '${appDir.path}/../${outsideDir.uri.pathSegments.where((String s) => s.isNotEmpty).last}/mine.jpg';

      await readPickedAvatar(
        XFile(sneaky),
        appDirectories: <String>[appDir.path],
      );

      expect(real.existsSync(), isTrue);
    });
  });
}

class _StatusAdapter implements HttpClientAdapter {
  _StatusAdapter(this.status);

  final int status;

  @override
  void close({bool force = false}) {}

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async => ResponseBody.fromString('', status);
}
