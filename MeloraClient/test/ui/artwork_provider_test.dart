import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/artwork_bytes_client.dart';
import 'package:melora_client/ui/artwork_provider.dart';

const String _id = '11111111-2222-3333-4444-555555555555';
const String _otherId = '66666666-7777-8888-9999-000000000000';
const Set<String> _profiles = <String>{'thumb', 'medium', 'large'};

typedef _Handler = FutureOr<ResponseBody> Function(RequestOptions options);

class _FakeAdapter implements HttpClientAdapter {
  _FakeAdapter(this.handler);
  _Handler handler;
  final List<String> requested = <String>[];
  int active = 0;
  int maxActive = 0;

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    requested.add(options.uri.toString());
    active++;
    if (active > maxActive) maxActive = active;
    try {
      return await handler(options);
    } finally {
      active--;
    }
  }

  @override
  void close({bool force = false}) {}
}

ResponseBody _bytes(List<int> bytes) =>
    ResponseBody.fromBytes(bytes, 200, headers: <String, List<String>>{});

ResponseBody _json(int status, String code, {Map<String, String>? headers}) =>
    ResponseBody.fromString(
      jsonEncode(<String, String>{'code': code}),
      status,
      headers: <String, List<String>>{
        for (final MapEntry<String, String> e
            in (headers ?? <String, String>{}).entries)
          e.key: <String>[e.value],
      },
    );

List<File> _filesIn(Directory directory) => directory.existsSync()
    ? directory.listSync(recursive: true).whereType<File>().toList()
    : <File>[];

void main() {
  late Directory dir;
  late ArtworkDiskCache cache;
  late _FakeAdapter adapter;
  late Dio dio;
  late DateTime clock;
  String ticket = 'a';

  ArtworkLoader makeLoader({int maxConcurrent = 6}) => ArtworkLoader(
    cache: cache,
    client: ArtworkBytesClient(dio),
    resolveUrl: (String id, String profile) =>
        'http://x/artwork/$id/$profile?ticket=$ticket',
    now: () => clock,
    maxConcurrent: maxConcurrent,
  );

  setUp(() async {
    dir = await Directory.systemTemp.createTemp('artwork_cache_test');
    cache = ArtworkDiskCache(
      directory: Directory('${dir.path}/artwork'),
      profiles: _profiles,
    );
    adapter = _FakeAdapter((_) => _bytes(<int>[1, 2, 3]));
    dio = Dio()..httpClientAdapter = adapter;
    clock = DateTime(2026, 1, 1);
    ticket = 'a';
  });

  tearDown(() async {
    if (await dir.exists()) await dir.delete(recursive: true);
  });

  group('clave', () {
    test(
      'un ticket distinto con el mismo id y perfil acierta en la caché',
      () async {
        final ArtworkLoader loader = makeLoader();
        final ArtworkLoadResult first = await loader.load(_id, 'thumb');
        expect(first, isA<ArtworkBytes>());
        expect((first as ArtworkBytes).fromDisk, isFalse);

        ticket = 'b';
        final ArtworkLoadResult second = await loader.load(_id, 'thumb');
        expect((second as ArtworkBytes).fromDisk, isTrue);
        expect(adapter.requested, hasLength(1));
      },
    );

    test(
      'el nombre del fichero es id-perfil y no contiene el ticket',
      () async {
        await makeLoader().load(_id, 'medium');
        final List<String> names = cache.directory
            .listSync()
            .map((FileSystemEntity e) => e.uri.pathSegments.last)
            .toList();
        expect(names, <String>['$_id-medium']);
      },
    );

    test(
      'el provider es igual con la misma clave y distinto con otro perfil',
      () {
        final ArtworkLoader loader = makeLoader();
        final ArtworkImageProvider a = ArtworkImageProvider(
          artworkId: _id,
          profile: 'thumb',
          loader: loader,
        );
        final ArtworkImageProvider b = ArtworkImageProvider(
          artworkId: _id,
          profile: 'thumb',
          loader: makeLoader(),
        );
        final ArtworkImageProvider c = ArtworkImageProvider(
          artworkId: _id,
          profile: 'large',
          loader: loader,
        );
        expect(a, equals(b));
        expect(a.hashCode, b.hashCode);
        expect(a, isNot(equals(c)));
      },
    );

    test(
      'id o perfil no válidos se rechazan y no tocan disco ni red',
      () async {
        final ArtworkLoader loader = makeLoader();
        for (final List<String> key in <List<String>>[
          <String>['../../etc/passwd', 'thumb'],
          <String>['not-a-uuid', 'thumb'],
          <String>[_id, 'huge'],
          <String>[_id, '../thumb'],
        ]) {
          expect(await loader.load(key[0], key[1]), isA<ArtworkFailed>());
        }
        expect(adapter.requested, isEmpty);
        expect(await cache.directory.exists(), isFalse);
        expect(
          () => cache.write('../x', 'thumb', Uint8List(1)),
          throwsArgumentError,
        );
        expect(() => cache.read(_id, 'nope'), throwsArgumentError);
      },
    );
  });

  test('un perfil no válido, aunque esté en el conjunto, no toca disco ni red', () async {
    final ArtworkDiskCache lax = ArtworkDiskCache(
      directory: Directory('${dir.path}/lax'),
      profiles: <String>{'../x', 'a/b', 'a' * 33},
    );
    final ArtworkLoader loader = ArtworkLoader(
      cache: lax,
      client: ArtworkBytesClient(dio),
      resolveUrl: (String id, String profile) => 'http://x/$id/$profile',
    );
    for (final String profile in <String>['../x', 'a/b', 'a' * 33]) {
      expect(await loader.load(_id, profile), isA<ArtworkFailed>());
      expect(lax.isValidKey(_id, profile), isFalse);
      expect(
        () => lax.write(_id, profile, Uint8List(1)),
        throwsArgumentError,
      );
    }
    expect(adapter.requested, isEmpty);
    expect(await lax.directory.exists(), isFalse);
  });

  group('disco', () {
    test(
      'la escritura es atómica: no queda temporal y no hay medio fichero',
      () async {
        await cache.write(_id, 'thumb', Uint8List.fromList(<int>[9, 9, 9]));
        final List<FileSystemEntity> entries = cache.directory.listSync();
        expect(entries, hasLength(1));
        expect(entries.single.path, endsWith('$_id-thumb'));
        expect(await (entries.single as File).readAsBytes(), <int>[9, 9, 9]);
      },
    );

    test('CF10 (RA3-1): un clear() a mitad de write no publica ni deja '
        'temporal', () async {
      final Future<void> writing = cache.write(
        _id,
        'thumb',
        Uint8List.fromList(<int>[9, 9, 9]),
      );
      final Future<void> clearing = cache.clear();
      await Future.wait(<Future<void>>[writing, clearing]);
      expect(_filesIn(cache.directory), isEmpty);
    });

    test('CF12 (RA4-1): una descarga que empezó antes de clear() no publica '
        'aunque su cargador siga vivo', () async {
      final Completer<ResponseBody> gate = Completer<ResponseBody>();
      adapter.handler = (_) => gate.future;
      final ArtworkLoader loader = makeLoader();
      final Future<ArtworkLoadResult> loading = loader.load(_id, 'thumb');
      await Future<void>.delayed(const Duration(milliseconds: 50));
      await cache.clear();
      gate.complete(_bytes(<int>[1, 2, 3]));
      await loading;
      expect(_filesIn(cache.directory), isEmpty);
    });

    test('CF10 (RA3-1): una descarga que acaba tras clear() no recrea la '
        'caché', () async {
      final Completer<ResponseBody> gate = Completer<ResponseBody>();
      adapter.handler = (_) => gate.future;
      final ArtworkLoader loader = makeLoader();
      final Future<ArtworkLoadResult> loading = loader.load(_id, 'thumb');
      await Future<void>.delayed(const Duration(milliseconds: 50));
      loader.dispose();
      await cache.clear();
      gate.complete(_bytes(<int>[1, 2, 3]));
      await loading;
      expect(_filesIn(cache.directory), isEmpty);
    });

    test('un temporal huérfano no cuenta ni se sirve', () async {
      await cache.directory.create(recursive: true);
      await File(
        '${cache.directory.path}/$_id-thumb.tmp-0',
      ).writeAsBytes(<int>[1]);
      expect(await cache.read(_id, 'thumb'), isNull);
    });

    test('desaloja los menos usados al pasar el tope', () async {
      final ArtworkDiskCache small = ArtworkDiskCache(
        directory: cache.directory,
        profiles: _profiles,
        maxBytes: 25,
      );
      final Uint8List ten = Uint8List(10);
      await small.write(_id, 'thumb', ten);
      await small.write(_id, 'medium', ten);
      // El perfil thumb fue el más antiguo; leerlo lo hace el más reciente.
      await File(
        '${small.directory.path}/$_id-medium',
      ).setLastModified(DateTime(2020));
      await small.read(_id, 'thumb');
      await small.write(_otherId, 'thumb', ten);

      expect(await small.read(_id, 'medium'), isNull);
      expect(await small.read(_id, 'thumb'), isNotNull);
      expect(await small.read(_otherId, 'thumb'), isNotNull);
    });

    test('un pase de poda que falla no envenena los siguientes', () async {
      int calls = 0;
      final ArtworkDiskCache small = ArtworkDiskCache(
        directory: cache.directory,
        profiles: _profiles,
        maxBytes: 15,
        deleteFile: (File file) async {
          if (calls++ == 0) throw StateError('fallo de la primera poda');
          await file.delete();
        },
      );
      final Uint8List ten = Uint8List(10);
      await small.write(_id, 'thumb', ten);
      // Este pase supera el tope, intenta borrar y el borrado revienta.
      await small.write(_id, 'medium', ten);
      expect(await small.read(_id, 'medium'), isNotNull);

      // El pase siguiente sí poda.
      await small.write(_otherId, 'thumb', ten);
      expect(calls, greaterThan(1));
      final int files = cache.directory
          .listSync()
          .whereType<File>()
          .where((File f) => !f.path.contains('.tmp-'))
          .length;
      expect(files, 1);
    });

    test('un fichero que desaparece durante la poda se tolera', () async {
      final ArtworkDiskCache small = ArtworkDiskCache(
        directory: cache.directory,
        profiles: _profiles,
        maxBytes: 15,
        deleteFile: (File file) async {
          await file.delete();
          throw PathNotFoundException(file.path, const OSError('gone', 2));
        },
      );
      final Uint8List ten = Uint8List(10);
      await small.write(_id, 'thumb', ten);
      await File(
        '${small.directory.path}/$_id-thumb',
      ).setLastModified(DateTime(2020));
      await small.write(_id, 'medium', ten);
      expect(await small.read(_id, 'medium'), isNotNull);
      expect(await small.read(_id, 'thumb'), isNull);
    });

    test('clear vacía la caché', () async {
      await cache.write(_id, 'thumb', Uint8List(4));
      await cache.clear();
      expect(await cache.directory.exists(), isFalse);
      expect(await cache.read(_id, 'thumb'), isNull);
    });

    test(
      'clearArtworkCacheDirectory sobre un directorio que no existe no falla',
      () async {
        await clearArtworkCacheDirectory(Directory('${dir.path}/nada'));
      },
    );
  });

  group('errores y Retry-After', () {
    test('404 pending conserva el fichero ya guardado', () async {
      await cache.write(_id, 'thumb', Uint8List.fromList(<int>[7]));
      adapter.handler = (_) => _json(
        404,
        'artwork.pending',
        headers: <String, String>{'retry-after': '5'},
      );
      final ArtworkLoadResult result = await makeLoader().load(_id, 'thumb');
      expect(result, isA<ArtworkBytes>());
      expect(adapter.requested, isEmpty);
      expect(await cache.read(_id, 'thumb'), <int>[7]);

      // Aunque llegara un 404 por la red, el fichero sigue.
      final ArtworkLoadResult other = await makeLoader().load(_id, 'large');
      expect(other, isA<ArtworkPending>());
      expect(await cache.read(_id, 'thumb'), <int>[7]);
    });

    test(
      '404 pending lleva su Retry-After y se respeta sin pedir de nuevo',
      () async {
        adapter.handler = (_) => _json(
          404,
          'artwork.pending',
          headers: <String, String>{'retry-after': '5'},
        );
        final ArtworkLoader loader = makeLoader();
        final ArtworkLoadResult first = await loader.load(_id, 'thumb');
        expect(
          (first as ArtworkPending).retryAfter,
          const Duration(seconds: 5),
        );
        expect(adapter.requested, hasLength(1));

        clock = clock.add(const Duration(seconds: 4));
        await loader.load(_id, 'thumb');
        expect(adapter.requested, hasLength(1));

        clock = clock.add(const Duration(seconds: 2));
        await loader.load(_id, 'thumb');
        expect(adapter.requested, hasLength(2));
      },
    );

    test('429 usa Retry-After, o 10 s si no lo trae', () async {
      adapter.handler = (_) => _json(
        429,
        'rate_limited',
        headers: <String, String>{'retry-after': '30'},
      );
      final ArtworkLoadResult limited = await makeLoader().load(_id, 'thumb');
      expect(
        (limited as ArtworkRateLimited).retryAfter,
        const Duration(seconds: 30),
      );

      adapter.handler = (_) => _json(429, 'rate_limited');
      final ArtworkLoadResult fallback = await makeLoader().load(
        _otherId,
        'thumb',
      );
      expect(
        (fallback as ArtworkRateLimited).retryAfter,
        const Duration(seconds: 10),
      );
    });

    test('404 unavailable, 401 y fallos de red se distinguen', () async {
      adapter.handler = (_) => _json(404, 'artwork.unavailable');
      expect(await makeLoader().load(_id, 'thumb'), isA<ArtworkUnavailable>());
      adapter.handler = (_) => _json(401, 'auth.unauthorized');
      expect(
        await makeLoader().load(_otherId, 'thumb'),
        isA<ArtworkUnauthorized>(),
      );
      adapter.handler = (RequestOptions o) =>
          throw DioException.connectionError(
            requestOptions: o,
            reason: 'ticket=secreto',
          );
      final ArtworkLoadResult failed = await makeLoader().load(_id, 'large');
      expect((failed as ArtworkFailed).reason, isNot(contains('secreto')));
    });
  });

  group('limitador', () {
    test('peticiones iguales en curso se comparten', () async {
      final Completer<void> gate = Completer<void>();
      adapter.handler = (_) async {
        await gate.future;
        return _bytes(<int>[1]);
      };
      final ArtworkLoader loader = makeLoader();
      final Future<ArtworkLoadResult> a = loader.load(_id, 'thumb');
      final Future<ArtworkLoadResult> b = loader.load(_id, 'thumb');
      gate.complete();
      await Future.wait(<Future<ArtworkLoadResult>>[a, b]);
      expect(adapter.requested, hasLength(1));
    });

    test('como mucho N a la vez y en serie por carátula', () async {
      final List<Completer<void>> gates = <Completer<void>>[];
      adapter.handler = (_) async {
        final Completer<void> gate = Completer<void>();
        gates.add(gate);
        await gate.future;
        return _bytes(<int>[1]);
      };
      final ArtworkLoader loader = makeLoader(maxConcurrent: 2);
      final List<Future<ArtworkLoadResult>> all = <Future<ArtworkLoadResult>>[
        loader.load(_id, 'thumb'),
        loader.load(_id, 'medium'), // mismo id: espera a la anterior
        loader.load(_otherId, 'thumb'),
        loader.load('aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee', 'thumb'),
      ];
      await Future<void>.delayed(const Duration(milliseconds: 200));
      expect(gates, hasLength(2));
      // Hasta las 4: con la máquina cargada, la siguiente petición puede tardar
      // más que esta espera, y su puerta se quedaría sin abrir para siempre.
      while (gates.length < 4 ||
          gates.any((Completer<void> g) => !g.isCompleted)) {
        for (final Completer<void> g in List<Completer<void>>.of(gates)) {
          if (!g.isCompleted) g.complete();
        }
        await Future<void>.delayed(const Duration(milliseconds: 50));
        await Future<void>.delayed(const Duration(milliseconds: 50));
      }
      await Future.wait(all);
      expect(adapter.maxActive, lessThanOrEqualTo(2));
      expect(adapter.requested, hasLength(4));
      final int firstId = adapter.requested.indexWhere(
        (String u) => u.contains('$_id/thumb'),
      );
      final int secondId = adapter.requested.indexWhere(
        (String u) => u.contains('$_id/medium'),
      );
      expect(firstId, lessThan(secondId));
    });
  });
}
