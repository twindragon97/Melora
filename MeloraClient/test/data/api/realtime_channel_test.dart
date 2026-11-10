// RealtimeChannel (M19 C1, docs/specifications/m19-realtime.md §1.6 y §3):
// transporte SSE simulado, tiempo manual, sin servidor.

import 'dart:async';
import 'dart:convert';

import 'package:dio/dio.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/api_client.dart';
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/data/api/realtime_channel.dart';
import 'package:melora_client/data/api/realtime_events.dart';
import 'package:melora_client/data/api/refresh_response.dart';
import 'package:melora_client/data/api/session_interceptor.dart';
import 'package:melora_client/data/api/sse_parser.dart';

import '../../support/realtime_fakes.dart';

const String _baseUrl = 'https://music.melora.io';

class _FakeAuthenticator implements SessionAuthenticator {
  _FakeAuthenticator();

  @override
  String? accessToken = 'old-token';
  int refreshed = 0;
  int ended = 0;

  @override
  Future<String?> currentRefreshToken() async => 'refresh-token';

  @override
  Future<void> onTokensRefreshed(RefreshResponse tokens) async {
    refreshed++;
    accessToken = tokens.accessToken;
  }

  @override
  Future<void> onSessionEnded() async {
    ended++;
    accessToken = null;
  }

  @override
  Future<void> onAccountDisabled() => onSessionEnded();
}

ResponseBody _json(int status, Map<String, Object?> body) =>
    ResponseBody.fromString(
      jsonEncode(body),
      status,
      headers: <String, List<String>>{
        Headers.contentTypeHeader: <String>['application/problem+json'],
      },
    );

class _Rig {
  _Rig({this.refreshResult = true, double jitter = 0}) {
    dio = createMeloraDio(platformName: 'windows')..httpClientAdapter = adapter;
    dio.interceptors.add(
      SessionInterceptor(
        dio: dio,
        authenticator: auth,
        authRepository: DioAuthRepository(dio),
        currentServerUrl: () => _baseUrl,
      ),
    );
    channel = RealtimeChannel(
      dio: dio,
      baseUrl: () => _baseUrl,
      refreshTokens: () async {
        refreshCalls++;
        return refreshResult;
      },
      scheduler: scheduler.call,
      random: () => jitter,
      now: () => clock,
    );
    channel.events.listen(received.add);
    channel.stateChanges.listen(states.add);
  }

  final SseAdapter adapter = SseAdapter();
  final ManualRealtimeScheduler scheduler = ManualRealtimeScheduler();
  final _FakeAuthenticator auth = _FakeAuthenticator();
  final List<RealtimeEvent> received = <RealtimeEvent>[];
  final List<RealtimeConnectionState> states = <RealtimeConnectionState>[];
  final bool refreshResult;
  DateTime clock = DateTime.utc(2026, 10, 20, 18);
  int refreshCalls = 0;
  late final Dio dio;
  late final RealtimeChannel channel;

  Future<void> start() async {
    channel.start();
    await pumpEventQueue();
  }

  Future<void> hello({int ttl = 840}) async {
    adapter.connections.last.send(helloEvent(ttl: ttl));
    await pumpEventQueue();
  }

  Future<void> dropLast() async {
    await adapter.connections.last.drop();
    await pumpEventQueue();
  }

  Future<void> fire(Duration delay) async {
    scheduler.fire(delay);
    await pumpEventQueue();
  }
}

/// Una foto con la forma de una fila de §2 (~450 B cada una), en una sola línea.
String _snapshotWithRows(int count) =>
    sseEvent('downloads.snapshot', <String, Object?>{
      'version': 412,
      'rows': <Object?>[
        for (int i = 0; i < count; i++)
          <String, Object?>{
            'job_id': 'job-$i-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee',
            'track_id': 'track-$i-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee',
            'attempt': 1,
            'progress_seq': i,
            'row_state': 'downloading',
            'phase': 'transcoding',
            'title': 'Una canción con un título bastante largo número $i',
            'artist': 'Un artista con nombre largo y notable',
            'album': 'Un álbum con nombre largo y notable de la colección',
            'cover_url': 'https://music.melora.io/api/v1/covers/$i.jpg',
            'download_progress': <String, Object?>{
              'bytes_done': 123456,
              'bytes_total': 4567890,
              'percent': 27,
            },
          },
      ],
      'summary': <String, Object?>{'queued': 3},
      'bulks': <Object?>[],
    });

String _oversizedLine() => 'data: ${'x' * (kSseMaxEventLength + 1)}';

/// Un tipo grande (tope de 32 MiB) con un data que lo supera.
String _oversizedSnapshot() =>
    'event: downloads.snapshot\ndata: ${'x' * (kSseMaxEventLength + 1)}';

Future<List<SseMessage>> _parse(
  List<String> chunks, {
  void Function()? onActivity,
}) => parseSse(
  Stream<List<int>>.fromIterable(chunks.map(bytes)),
  onActivity: onActivity,
).toList();

void main() {
  group('analizador SSE', () {
    test('un evento partido en mitad de una línea y de un carácter', () async {
      final List<int> all = utf8.encode('event: a\ndata: ñandú\n\n');
      final int cut = all.indexOf(0xC3) + 1; // en medio de la "ñ"
      final List<SseMessage> out = await parseSse(
        Stream<List<int>>.fromIterable(<List<int>>[
          all.sublist(0, cut),
          all.sublist(cut),
        ]),
      ).toList();
      expect(out.single.event, 'a');
      expect(out.single.data, 'ñandú');
    });

    test('CRLF, CR solo, y CRLF partido entre dos trozos', () async {
      final List<SseMessage> out = await _parse(<String>[
        'event: a\r\ndata: 1\r\n\r\n',
        'event: b\rdata: 2\r\r',
        'event: c\r',
        '\ndata: 3\r',
        '\n\r',
        '\n',
      ]);
      expect(out.map((SseMessage m) => '${m.event}:${m.data}'), <String>[
        'a:1',
        'b:2',
        'c:3',
      ]);
    });

    test('un trozo vacío entre un CR y su LF no parte el CRLF', () async {
      final List<SseMessage> out = await _parse(<String>[
        'event: a\r',
        '',
        '\ndata: 1\r\n\r\n',
      ]);
      expect(out.map((SseMessage m) => '${m.event}:${m.data}'), <String>[
        'a:1',
      ]);
    });

    test('varias líneas data se unen con salto; comentarios e id', () async {
      final List<SseMessage> out = await _parse(<String>[
        ': latido\n',
        'id: 7\nevent: x\ndata: uno\ndata: dos\ndata:\n\n',
      ]);
      expect(out.single.data, 'uno\ndos\n');
      expect(out.single.id, '7');
    });

    test('sin event: es "message"; sin data no se entrega; EOF sin línea en '
        'blanco no entrega el evento a medias', () async {
      final List<SseMessage> out = await _parse(<String>[
        'data: hola\n\n',
        'event: vacio\n\n',
        'event: roto\ndata: x',
      ]);
      expect(out, hasLength(1));
      expect(out.single.event, 'message');
    });

    test('una línea por encima del tope falla sin eco del contenido', () async {
      final String secret = 'secreto' * (kSseMaxEventLength ~/ 7 + 1);
      await expectLater(
        _parse(<String>['data: $secret']),
        throwsA(
          isA<SseLimitExceeded>().having(
            (SseLimitExceeded e) => e.toString(),
            'toString',
            isNot(contains('secreto')),
          ),
        ),
      );
      await expectLater(
        _parse(<String>['data: $secret\n\n']),
        throwsA(isA<SseLimitExceeded>()),
      );
    });

    test('un evento que nunca se cierra supera el tope y falla', () async {
      final String line = 'data: ${'y' * (1024 * 1024)}\n';
      await expectLater(
        _parse(List<String>.filled(40, line)),
        throwsA(isA<SseLimitExceeded>()),
      );
    });

    test('una foto legítima de 10 000 filas, en una línea y en trozos de '
        '64 KiB, pasa el analizador', () async {
      final String text = _snapshotWithRows(10000);
      expect(text.length, greaterThan(64 * 1024));
      final List<String> chunks = <String>[
        for (int i = 0; i < text.length; i += 64 * 1024)
          text.substring(
            i,
            i + 64 * 1024 > text.length ? text.length : i + 64 * 1024,
          ),
      ];
      final List<SseMessage> out = await _parse(chunks);
      final RealtimeEvent? event = parseRealtimeEvent(
        out.single.event,
        out.single.data,
      );
      expect((event! as DownloadsSnapshotEvent).rows, hasLength(10000));
    });

    test('L1: una línea que no es data por encima de 256 B falla, venga en '
        'un trozo o en varios', () async {
      final String longName = 'n' * 257;
      for (final String field in <String>['event', 'id', 'retry', '']) {
        final String line = '$field:$longName';
        await expectLater(
          _parse(<String>['$line\ndata: x\n\n']),
          throwsA(isA<SseLimitExceeded>()),
          reason: 'línea completa $field',
        );
        await expectLater(
          _parse(<String>[line.substring(0, 200), line.substring(200)]),
          throwsA(isA<SseLimitExceeded>()),
          reason: 'línea sin fin $field',
        );
      }
      final List<SseMessage> ok = await _parse(<String>[
        'event: ${'n' * 200}\ndata: x\n\n',
      ]);
      expect(ok.single.data, 'x');
    });

    test('L2: download.progress de 100 KiB falla; el desconocido también; '
        'downloads.snapshot de 10 000 filas pasa', () async {
      final String big = 'x' * (100 * 1024);
      await expectLater(
        _parse(<String>['event: download.progress\ndata: $big\n\n']),
        throwsA(isA<SseLimitExceeded>()),
      );
      await expectLater(
        _parse(<String>['event: desconocido\ndata: $big\n\n']),
        throwsA(isA<SseLimitExceeded>()),
      );
      await expectLater(
        _parse(<String>[
          'event: download.progress\ndata: ${'y' * 40000}\n',
          'data: ${'y' * 40000}\n\n',
        ]),
        throwsA(isA<SseLimitExceeded>()),
      );
      await expectLater(
        _parse(<String>['event: x\ndata: $big']),
        throwsA(isA<SseLimitExceeded>()),
      );
      final List<SseMessage> out = await _parse(<String>[
        _snapshotWithRows(10000),
      ]);
      expect(out.single.event, 'downloads.snapshot');
      expect(out.single.data.length, greaterThan(100 * 1024));
    });

    test('L2: el tope de 32 MiB rige para un tipo grande, entero y en '
        'trozos', () async {
      final String line = 'data: ${'x' * (kSseMaxEventLength + 1)}\n\n';
      await expectLater(
        _parse(<String>['event: downloads.snapshot\n$line']),
        throwsA(isA<SseLimitExceeded>()),
      );
      final String text = 'event: downloads.changed\n$line';
      const int chunk = 1024 * 1024;
      await expectLater(
        _parse(<String>[
          for (int i = 0; i < text.length; i += chunk)
            text.substring(
              i,
              i + chunk > text.length ? text.length : i + chunk,
            ),
        ]),
        throwsA(isA<SseLimitExceeded>()),
      );
    });

    test('L2: un data anterior al event rige con el tope pequeño', () async {
      await expectLater(
        _parse(<String>[
          'data: ${'x' * (100 * 1024)}\nevent: downloads.snapshot\n\n',
        ]),
        throwsA(isA<SseLimitExceeded>()),
      );
    });

    test('onActivity cuenta cada trozo, también el que solo trae un '
        'comentario', () async {
      int activity = 0;
      await _parse(<String>[
        ': a\n',
        ': b\n',
        'data: x\n\n',
      ], onActivity: () => activity++);
      expect(activity, 3);
    });
  });

  group('interpretación de eventos', () {
    String envelope(Map<String, Object?> data) =>
        jsonEncode(<String, Object?>{'v': 1, 'type': 't', 'data': data});

    test('L1: el registro de un evento descartado trunca el nombre a 64 '
        'caracteres', () {
      final List<String?> logged = <String?>[];
      final DebugPrintCallback original = debugPrint;
      debugPrint = (String? message, {int? wrapWidth}) => logged.add(message);
      addTearDown(() => debugPrint = original);

      parseRealtimeEvent('z' * 500, 'no es json');

      expect(logged, hasLength(1));
      expect(logged.single, contains('z' * kLoggedEventNameLength));
      expect(
        logged.single,
        isNot(contains('z' * (kLoggedEventNameLength + 1))),
      );
    });

    test('el nombre del registro no lleva caracteres de control ni parte '
        'un par sustituto', () {
      expect(loggableEventName('a\nb\r\u0000c\u007Fd'), 'a?b??c?d');
      const String emoji = '\u{1F3B5}';
      final String name = 'z' * (kLoggedEventNameLength - 1) + emoji;
      final String shown = loggableEventName(name);
      expect(shown, '${'z' * (kLoggedEventNameLength - 1)}…');
      expect(
        shown.codeUnits.where((int unit) => unit >= 0xD800 && unit <= 0xDFFF),
        isEmpty,
      );
      expect(loggableEventName('short'), 'short');
    });

    test('los siete tipos', () {
      expect(
        parseRealtimeEvent(
          'hello',
          envelope(<String, Object?>{
            'session_id': 's',
            'heartbeat_s': 15,
            'stream_ttl_s': 840,
          }),
        ),
        isA<RealtimeHello>().having(
          (RealtimeHello e) => e.streamTtlSeconds,
          'ttl',
          840,
        ),
      );
      final RealtimeEvent? snapshot = parseRealtimeEvent(
        'downloads.snapshot',
        envelope(<String, Object?>{
          'version': 412,
          'rows': <Object?>[
            <String, Object?>{'job_id': 'j', 'attempt': 1, 'progress_seq': 7},
          ],
          'summary': <String, Object?>{'queued': 3},
          'bulks': <Object?>[],
        }),
      );
      expect(snapshot, isA<DownloadsSnapshotEvent>());
      expect(
        (snapshot! as DownloadsSnapshotEvent).rows.single['progress_seq'],
        7,
      );

      final RealtimeEvent? changed = parseRealtimeEvent(
        'downloads.changed',
        envelope(<String, Object?>{
          'version': 415,
          'upserts': <Object?>[],
          'removed': <Object?>[
            <String, Object?>{'track_id': 't', 'row_state': 'available'},
          ],
          'bulks': <Object?>[],
          'summary': <String, Object?>{},
        }),
      );
      expect((changed! as DownloadsChangedEvent).removed, hasLength(1));

      final RealtimeEvent? progress = parseRealtimeEvent(
        'download.progress',
        envelope(<String, Object?>{
          'job_id': 'j',
          'track_id': null,
          'attempt': 1,
          'progress_seq': 8,
          'percent': 30,
        }),
      );
      expect((progress! as DownloadProgressEvent).percent, 30.0);

      expect(
        (parseRealtimeEvent(
                  'reauthorize_required',
                  envelope(<String, Object?>{'reason': 'session_invalid'}),
                )!
                as ReauthorizeRequiredEvent)
            .reason,
        ReauthorizeReason.sessionInvalid,
      );
      final StreamClosingEvent closing =
          parseRealtimeEvent(
                'stream_closing',
                envelope(<String, Object?>{
                  'reason': 'superseded',
                  'retryable': false,
                }),
              )!
              as StreamClosingEvent;
      expect(closing.isSuperseded, isTrue);
      expect(closing.retryable, isFalse);
    });

    test('tipo desconocido (incluido ping) se ignora', () {
      expect(parseRealtimeEvent('ping', envelope(<String, Object?>{})), isNull);
      expect(
        parseRealtimeEvent('algo.nuevo', envelope(<String, Object?>{})),
        isNull,
      );
    });

    // Forma real: ejemplo de `m24c-downloads.md` §1.3.
    Map<String, Object?> adminQueueBody() => <String, Object?>{
      'stats': <String, Object?>{
        'downloading': 2,
        'queued': 4,
        'failed': 9,
        'retryable_failed': 7,
      },
      'accounts': <Object?>[
        <String, Object?>{
          'user_id': 'u-1',
          'display_name': 'joel',
          'username': 'joel',
          'avatar_version': 'v1',
          'jobs': 3,
          'tag': 'active',
        },
      ],
      'pause': <String, Object?>{
        'paused': false,
        'paused_at': null,
        'paused_by': null,
      },
      'brake': <String, Object?>{
        'state': 'none',
        'reason': null,
        'until': null,
      },
      'max_parallel_jobs': 2,
      'max_parallel_jobs_limit': 4,
      'generated_at': '2026-11-09T13:20:00.123456+00:00',
    };

    test('admin.downloads_queue.changed: parsea el cuerpo del GET', () {
      final RealtimeEvent? event = parseRealtimeEvent(
        'admin.downloads_queue.changed',
        envelope(adminQueueBody()),
      );

      final AdminDownloadsQueueChangedEvent queue =
          event! as AdminDownloadsQueueChangedEvent;
      expect(queue.queue.maxParallelJobs, 2);
      expect(
        queue.queue.generatedAt,
        DateTime.parse('2026-11-09T13:20:00.123456+00:00'),
      );
      expect(queue.queue.accounts, hasLength(1));
    });

    test('admin.downloads_queue.changed sin stats se descarta', () {
      final Map<String, Object?> body = adminQueueBody()..remove('stats');
      final DebugPrintCallback original = debugPrint;
      debugPrint = (String? message, {int? wrapWidth}) {};
      addTearDown(() => debugPrint = original);

      expect(
        parseRealtimeEvent('admin.downloads_queue.changed', envelope(body)),
        isNull,
      );
    });

    test(
      'un nombre parecido a admin.downloads_queue.changed es desconocido',
      () {
        expect(
          parseRealtimeEvent(
            'admin.downloads_queue.change',
            envelope(adminQueueBody()),
          ),
          isNull,
        );
      },
    );

    test('el registro de un evento roto no incluye su cuerpo', () {
      final List<String?> logged = <String?>[];
      final DebugPrintCallback original = debugPrint;
      debugPrint = (String? message, {int? wrapWidth}) => logged.add(message);
      addTearDown(() => debugPrint = original);

      expect(parseRealtimeEvent('hello', '{SECRETO-EN-EL-CUERPO'), isNull);

      expect(logged, hasLength(1));
      expect(logged.single, contains('hello'));
      expect(logged.single, contains('FormatException'));
      expect(logged.single, isNot(contains('SECRETO')));
    });

    test('JSON roto, sobre sin data o campo ausente: se descartan', () {
      expect(parseRealtimeEvent('hello', '{no es json'), isNull);
      expect(parseRealtimeEvent('hello', '[1,2]'), isNull);
      expect(parseRealtimeEvent('hello', '{"v":1}'), isNull);
      expect(
        parseRealtimeEvent(
          'hello',
          envelope(<String, Object?>{'session_id': 's'}),
        ),
        isNull,
      );
      expect(
        parseRealtimeEvent(
          'reauthorize_required',
          envelope(<String, Object?>{'reason': 'otra'}),
        ),
        isNull,
      );
    });
  });

  group('canal', () {
    test(
      'la petición lleva el token en la cabecera y nunca en la URL',
      () async {
        final _Rig rig = _Rig();
        await rig.start();

        final RequestOptions request = rig.adapter.requests.single;
        expect(request.uri.path, '/api/v1/events');
        expect(request.uri.hasQuery, isFalse);
        expect(request.uri.toString(), isNot(contains('old-token')));
        expect(rig.adapter.authorizationHeaders.single, 'Bearer old-token');
        expect(request.responseType, ResponseType.stream);
        expect(request.receiveTimeout, Duration.zero);
        expect(rig.channel.state, isA<RealtimeConnecting>());
      },
    );

    test('hello abre el canal; los eventos salen en orden; un evento roto no '
        'lo tumba', () async {
      final _Rig rig = _Rig();
      await rig.start();
      rig.adapter.connections.last
        ..send(helloEvent())
        ..send('event: downloads.snapshot\ndata: {roto\n\n')
        ..send(': latido\n\n')
        ..send(sseEvent('ping', <String, Object?>{}))
        ..send(
          sseEvent('download.progress', <String, Object?>{
            'job_id': 'j',
            'attempt': 1,
            'progress_seq': 1,
          }),
        );
      await pumpEventQueue();

      expect(rig.channel.state, isA<RealtimeOpen>());
      expect(rig.received.map((RealtimeEvent e) => e.runtimeType), <Type>[
        RealtimeHello,
        DownloadProgressEvent,
      ]);
    });

    test('hello y cierre en bucle: el backoff crece, no se reinicia', () async {
      final _Rig rig = _Rig();
      await rig.start();
      for (final int seconds in <int>[1, 2, 4, 8, 10, 10]) {
        await rig.hello();
        rig.clock = rig.clock.add(const Duration(seconds: 1));
        await rig.dropLast();
        expect(
          rig.channel.state,
          isA<RealtimeRetrying>().having(
            (RealtimeRetrying s) => s.nextDelay,
            'nextDelay',
            Duration(seconds: seconds),
          ),
        );
        await rig.fire(Duration(seconds: seconds));
      }
    });

    test('Retry-After enorme se acota a 300 s', () async {
      final _Rig rig = _Rig();
      rig.adapter.respondWith = (RequestOptions o) => ResponseBody.fromString(
        '{}',
        503,
        headers: <String, List<String>>{
          'retry-after': <String>['86400'],
        },
      );
      await rig.start();
      expect(
        rig.channel.state,
        const RealtimeRetrying(attempt: 1, nextDelay: Duration(seconds: 300)),
      );
    });

    test('401 sin cuerpo legible en el canal: backoff, no sesión muerta; '
        'en otra petición sí la cierra', () async {
      final _Rig rig = _Rig();
      rig.adapter.respondWith = (RequestOptions o) =>
          ResponseBody.fromString('<html>no json</html>', 401);
      await rig.start();

      expect(rig.auth.ended, 0);
      expect(rig.channel.state, isA<RealtimeRetrying>());

      await expectLater(
        rig.dio.get<dynamic>('$_baseUrl/api/v1/otra'),
        throwsA(isA<DioException>()),
      );
      expect(rig.auth.ended, 1);
    });

    test('una línea sin fin cierra el flujo y reintenta', () async {
      final _Rig rig = _Rig();
      await rig.start();
      await rig.hello();
      rig.adapter.connections.last.send(_oversizedLine());
      await pumpEventQueue();
      expect(rig.channel.state, isA<RealtimeRetrying>());
    });

    test('una foto de 10 000 filas llega como evento y el canal sigue '
        'abierto', () async {
      final _Rig rig = _Rig();
      await rig.start();
      await rig.hello();
      rig.adapter.connections.last.send(_snapshotWithRows(10000));
      await pumpEventQueue();
      expect(rig.channel.state, isA<RealtimeOpen>());
      expect(
        rig.received.whereType<DownloadsSnapshotEvent>().single.rows,
        hasLength(10000),
      );
    });

    test('tres excesos seguidos dejan el canal no disponible, sin más '
        'reintentos', () async {
      final _Rig rig = _Rig();
      await rig.start();
      for (final int seconds in <int>[1, 2]) {
        await rig.hello();
        rig.adapter.connections.last.send(_oversizedLine());
        await pumpEventQueue();
        expect(rig.channel.state, isA<RealtimeRetrying>());
        await rig.fire(Duration(seconds: seconds));
      }
      await rig.hello();
      rig.adapter.connections.last.send(_oversizedLine());
      await pumpEventQueue();

      expect(
        rig.channel.state,
        const RealtimeUnavailable(kRealtimeOversizedStatus),
      );
      expect(rig.scheduler.pendingDelays, isEmpty);
      expect(rig.adapter.requests, hasLength(3));
    });

    test('tres excesos seguidos de un tipo grande (tope de 32 MiB) dejan '
        'el canal no disponible', () async {
      final _Rig rig = _Rig();
      await rig.start();
      for (final int seconds in <int>[1, 2]) {
        await rig.hello();
        rig.adapter.connections.last.send(_oversizedSnapshot());
        await pumpEventQueue();
        expect(rig.channel.state, isA<RealtimeRetrying>());
        await rig.fire(Duration(seconds: seconds));
      }
      await rig.hello();
      rig.adapter.connections.last.send(_oversizedSnapshot());
      await pumpEventQueue();

      expect(
        rig.channel.state,
        const RealtimeUnavailable(kRealtimeOversizedStatus),
      );
    });

    test('L1: un downloads.snapshot ilegible por encima de 64 KiB cuenta '
        'como exceso aunque no supere el tope de 32 MiB', () async {
      final _Rig rig = _Rig();
      await rig.start();
      final String garbage =
          'event: downloads.snapshot\ndata: ${'x' * (100 * 1024)}\n\n';
      for (final int seconds in <int>[1, 2]) {
        await rig.hello();
        rig.adapter.connections.last.send(garbage);
        await pumpEventQueue();
        expect(rig.channel.state, isA<RealtimeRetrying>());
        await rig.fire(Duration(seconds: seconds));
      }
      await rig.hello();
      rig.adapter.connections.last.send(garbage);
      await pumpEventQueue();

      expect(
        rig.channel.state,
        const RealtimeUnavailable(kRealtimeOversizedStatus),
      );
      expect(rig.scheduler.pendingDelays, isEmpty);
    });

    test('un evento correcto entre excesos reinicia la cuenta', () async {
      final _Rig rig = _Rig();
      await rig.start();
      for (final int seconds in <int>[1, 2]) {
        await rig.hello();
        rig.adapter.connections.last.send(_oversizedLine());
        await pumpEventQueue();
        await rig.fire(Duration(seconds: seconds));
      }
      await rig.hello();
      rig.adapter.connections.last.send(_snapshotWithRows(1));
      await pumpEventQueue();
      rig.adapter.connections.last.send(_oversizedLine());
      await pumpEventQueue();

      expect(rig.channel.state, isA<RealtimeRetrying>());
    });

    test('start desde 413 deja un solo intento: si vuelve a excederse, 413 '
        'en el acto', () async {
      final _Rig rig = _Rig();
      await rig.start();
      for (final int seconds in <int>[1, 2]) {
        await rig.hello();
        rig.adapter.connections.last.send(_oversizedLine());
        await pumpEventQueue();
        await rig.fire(Duration(seconds: seconds));
      }
      await rig.hello();
      rig.adapter.connections.last.send(_oversizedLine());
      await pumpEventQueue();
      expect(
        rig.channel.state,
        const RealtimeUnavailable(kRealtimeOversizedStatus),
      );

      await rig.start();
      await rig.hello();
      rig.adapter.connections.last.send(_oversizedLine());
      await pumpEventQueue();

      expect(
        rig.channel.state,
        const RealtimeUnavailable(kRealtimeOversizedStatus),
      );
      expect(rig.adapter.requests, hasLength(4));
      expect(rig.scheduler.pendingDelays, isEmpty);
    });

    test('un fallo de otro tipo entre excesos reinicia la cuenta', () async {
      final _Rig rig = _Rig();
      await rig.start();
      for (final int seconds in <int>[1, 2]) {
        await rig.hello();
        rig.adapter.connections.last.send(_oversizedLine());
        await pumpEventQueue();
        await rig.fire(Duration(seconds: seconds));
      }
      // La tercera conexión falla con un 500 antes de poder dar un hello.
      rig.adapter.respondWith = (RequestOptions o) =>
          ResponseBody.fromString('boom', 500);
      await rig.dropLast();
      await rig.fire(rig.scheduler.pendingDelays.single);
      rig.adapter.respondWith = (RequestOptions o) => null;
      await rig.fire(rig.scheduler.pendingDelays.single);
      await rig.hello();
      rig.adapter.connections.last.send(_oversizedLine());
      await pumpEventQueue();

      expect(rig.channel.state, isA<RealtimeRetrying>());
    });

    test('un fallo de otro tipo entre dos 401 ilegibles reinicia la '
        'cuenta', () async {
      final _Rig rig = _Rig();
      rig.adapter.respondWith = (RequestOptions o) =>
          ResponseBody.fromString('<html>no json</html>', 401);
      await rig.start();
      rig.adapter.respondWith = (RequestOptions o) =>
          ResponseBody.fromString('boom', 500);
      await rig.fire(rig.scheduler.pendingDelays.single);
      rig.adapter.respondWith = (RequestOptions o) =>
          ResponseBody.fromString('<html>no json</html>', 401);
      await rig.fire(rig.scheduler.pendingDelays.single);

      expect(rig.refreshCalls, 0);
      expect(rig.channel.state, isA<RealtimeRetrying>());
    });

    test('401 ilegible: el 2.º seguido renueva y reintenta, el 3.º deja el '
        'canal no disponible sin cerrar la sesión', () async {
      final _Rig rig = _Rig();
      rig.adapter.respondWith = (RequestOptions o) =>
          ResponseBody.fromString('<html>no json</html>', 401);
      await rig.start();
      expect(rig.channel.state, isA<RealtimeRetrying>());
      expect(rig.refreshCalls, 0);

      await rig.fire(const Duration(seconds: 1));

      expect(rig.refreshCalls, 1);
      expect(rig.adapter.requests, hasLength(3));
      expect(rig.channel.state, const RealtimeUnavailable(401));
      expect(rig.scheduler.pendingDelays, isEmpty);
      expect(rig.auth.ended, 0);
    });

    test('L3: start desde 401 ilegible final deja un único intento: el '
        'siguiente 401 ilegible es no disponible sin renovar', () async {
      final _Rig rig = _Rig();
      rig.adapter.respondWith = (RequestOptions o) =>
          ResponseBody.fromString('<html>no json</html>', 401);
      await rig.start();
      await rig.fire(const Duration(seconds: 1));
      expect(rig.channel.state, const RealtimeUnavailable(401));
      expect(rig.refreshCalls, 1);

      await rig.start();

      expect(rig.channel.state, const RealtimeUnavailable(401));
      expect(rig.refreshCalls, 1);
      expect(rig.adapter.requests, hasLength(4));
      expect(rig.scheduler.pendingDelays, isEmpty);
    });

    test('M1: 401 ilegible final, pause y start: sigue siendo un único '
        'intento, sin renovar', () async {
      final _Rig rig = _Rig();
      rig.adapter.respondWith = (RequestOptions o) =>
          ResponseBody.fromString('<html>no json</html>', 401);
      await rig.start();
      await rig.fire(const Duration(seconds: 1));
      expect(rig.channel.state, const RealtimeUnavailable(401));
      expect(rig.refreshCalls, 1);

      rig.channel.pause();
      expect(rig.channel.state, isA<RealtimeStopped>());
      await rig.start();

      expect(rig.channel.state, const RealtimeUnavailable(401));
      expect(rig.refreshCalls, 1);
      expect(rig.adapter.requests, hasLength(4));
      expect(rig.scheduler.pendingDelays, isEmpty);
    });

    test('M1: 413, pause y start: sigue siendo un único intento', () async {
      final _Rig rig = _Rig();
      await rig.start();
      for (final int seconds in <int>[1, 2]) {
        await rig.hello();
        rig.adapter.connections.last.send(_oversizedLine());
        await pumpEventQueue();
        await rig.fire(Duration(seconds: seconds));
      }
      await rig.hello();
      rig.adapter.connections.last.send(_oversizedLine());
      await pumpEventQueue();
      expect(
        rig.channel.state,
        const RealtimeUnavailable(kRealtimeOversizedStatus),
      );

      rig.channel.pause();
      await rig.start();
      await rig.hello();
      rig.adapter.connections.last.send(_oversizedLine());
      await pumpEventQueue();

      expect(
        rig.channel.state,
        const RealtimeUnavailable(kRealtimeOversizedStatus),
      );
      expect(rig.adapter.requests, hasLength(4));
    });

    test('M1: un hello tras el no disponible olvida el último estado: otra '
        'pausa y start empiezan de cero', () async {
      final _Rig rig = _Rig();
      bool reject = true;
      rig.adapter.respondWith = (RequestOptions o) =>
          reject ? ResponseBody.fromString('<html>no json</html>', 401) : null;
      await rig.start();
      await rig.fire(const Duration(seconds: 1));
      expect(rig.channel.state, const RealtimeUnavailable(401));

      reject = false;
      await rig.start();
      await rig.hello();
      rig.channel.pause();
      reject = true;
      await rig.start();

      expect(rig.channel.state, isA<RealtimeRetrying>());
    });

    test('un hello entre dos 401 ilegibles reinicia la cuenta', () async {
      final _Rig rig = _Rig();
      bool reject = true;
      rig.adapter.respondWith = (RequestOptions o) =>
          reject ? ResponseBody.fromString('<html>no json</html>', 401) : null;
      await rig.start();
      reject = false;
      await rig.fire(const Duration(seconds: 1));
      await rig.hello();
      reject = true;
      await rig.dropLast();
      await rig.fire(const Duration(seconds: 2));

      expect(rig.refreshCalls, 0);
      expect(rig.channel.state, isA<RealtimeRetrying>());
    });

    test('backoff 1, 2, 4, 8, 10, 10 s y se reinicia con hello', () async {
      final _Rig rig = _Rig();
      await rig.start();

      for (final int seconds in <int>[1, 2, 4, 8, 10, 10]) {
        await rig.dropLast();
        expect(
          rig.channel.state,
          RealtimeRetrying(
            attempt: rig.states.whereType<RealtimeRetrying>().length,
            nextDelay: Duration(seconds: seconds),
          ),
        );
        await rig.fire(Duration(seconds: seconds));
      }
      expect(rig.adapter.opened, 7);

      await rig.hello();
      rig.clock = rig.clock.add(kRealtimeHealthyAfter);
      await rig.dropLast();
      expect(
        rig.channel.state,
        const RealtimeRetrying(attempt: 1, nextDelay: Duration(seconds: 1)),
      );
    });

    test('el jitter solo acorta: nunca supera el tope', () async {
      final _Rig rig = _Rig(jitter: 1);
      await rig.start();
      await rig.dropLast();
      expect(
        rig.channel.state,
        const RealtimeRetrying(
          attempt: 1,
          nextDelay: Duration(milliseconds: 800),
        ),
      );
    });

    test('503 con Retry-After: 10 espera al menos eso', () async {
      final _Rig rig = _Rig();
      rig.adapter.respondWith = (RequestOptions o) => ResponseBody.fromString(
        '{}',
        503,
        headers: <String, List<String>>{
          'retry-after': <String>['10'],
        },
      );
      await rig.start();
      expect(
        rig.channel.state,
        const RealtimeRetrying(attempt: 1, nextDelay: Duration(seconds: 10)),
      );
    });

    for (final int status in <int>[404, 403, 400]) {
      test('$status: el canal queda no disponible, sin temporizadores; start '
          'lo intenta una vez', () async {
        final _Rig rig = _Rig();
        rig.adapter.respondWith = (RequestOptions o) =>
            ResponseBody.fromString('{}', status);
        await rig.start();

        expect(rig.channel.state, RealtimeUnavailable(status));
        expect(rig.scheduler.pendingDelays, isEmpty);
        expect(rig.adapter.requests, hasLength(1));
        rig.scheduler.fireAllPending();
        await pumpEventQueue();
        expect(rig.adapter.requests, hasLength(1));

        await rig.start();
        expect(rig.adapter.requests, hasLength(2));
        expect(rig.channel.state, RealtimeUnavailable(status));
      });
    }

    test('500 y los errores de red siguen con backoff', () async {
      final _Rig rig = _Rig();
      rig.adapter.respondWith = (RequestOptions o) =>
          ResponseBody.fromString('{}', 500);
      await rig.start();
      expect(
        rig.channel.state,
        const RealtimeRetrying(attempt: 1, nextDelay: Duration(seconds: 1)),
      );
    });

    test('401 token_expired con respuesta en flujo: un solo refresco, un '
        'reintento, la sesión sigue viva y el canal abre', () async {
      final _Rig rig = _Rig();
      rig.adapter.respondWith = (RequestOptions o) {
        if (o.path.contains('/auth/refresh')) {
          return _json(200, <String, Object?>{
            'access_token': 'new-token',
            'token_type': 'Bearer',
            'expires_in': 900,
            'refresh_token': 'new-refresh',
            'refresh_expires_in': 7776000,
            'session_id': 's',
          });
        }
        if (o.headers['Authorization'] == 'Bearer old-token') {
          return _json(401, <String, Object?>{'code': 'auth.token_expired'});
        }
        return null;
      };
      await rig.start();
      await rig.hello();

      expect(rig.auth.refreshed, 1);
      expect(rig.auth.ended, 0);
      expect(
        rig.adapter.requests.where(
          (RequestOptions r) => r.path.contains('/auth/refresh'),
        ),
        hasLength(1),
      );
      expect(rig.adapter.authorizationHeaders.last, 'Bearer new-token');
      expect(rig.channel.state, isA<RealtimeOpen>());
    });

    test(
      'stream_closing reintentable: backoff y sin renovar el token',
      () async {
        final _Rig rig = _Rig();
        await rig.start();
        await rig.hello();
        rig.adapter.connections.last.send(
          sseEvent('stream_closing', <String, Object?>{
            'reason': 'server_unavailable',
            'retryable': true,
          }),
        );
        await pumpEventQueue();

        expect(
          rig.channel.state,
          const RealtimeRetrying(attempt: 1, nextDelay: Duration(seconds: 1)),
        );
        expect(rig.adapter.connections.last.wasCancelled, isTrue);
        expect(rig.refreshCalls, 0);
        await rig.fire(const Duration(seconds: 1));
        expect(rig.adapter.opened, 2);
        expect(rig.refreshCalls, 0);
      },
    );

    test(
      'superseded: no reconecta aunque venza todo; start() lo reintenta',
      () async {
        final _Rig rig = _Rig();
        await rig.start();
        await rig.hello();
        rig.adapter.connections.last.send(
          sseEvent('stream_closing', <String, Object?>{
            'reason': 'superseded',
            'retryable': false,
          }),
        );
        await pumpEventQueue();

        expect(rig.channel.state, isA<RealtimeDisplaced>());
        expect(rig.states.whereType<RealtimeRetrying>(), isEmpty);
        rig.scheduler.fireAllPending();
        await pumpEventQueue();
        expect(rig.adapter.opened, 1);
        expect(rig.scheduler.pendingDelays, isEmpty);

        await rig.start();
        expect(rig.adapter.opened, 2);
        expect(rig.channel.state, isA<RealtimeConnecting>());
      },
    );

    test('45 s de silencio reconectan; cualquier byte, comentario incluido, '
        'rearma el vigilante', () async {
      final _Rig rig = _Rig();
      await rig.start();
      await rig.hello();
      expect(rig.scheduler.pendingCount(kRealtimeSilenceTimeout), 1);

      rig.adapter.connections.last.send(': latido\n\n');
      await pumpEventQueue();
      expect(rig.scheduler.pendingCount(kRealtimeSilenceTimeout), 1);
      expect(rig.channel.state, isA<RealtimeOpen>());

      await rig.fire(kRealtimeSilenceTimeout);
      expect(
        rig.channel.state,
        const RealtimeRetrying(attempt: 1, nextDelay: Duration(seconds: 1)),
      );
      expect(rig.adapter.connections.last.wasCancelled, isTrue);
    });

    test('reauthorize_required: renueva y reabre en el acto si el canal era '
        'sano', () async {
      final _Rig rig = _Rig();
      await rig.start();
      await rig.hello();
      rig.clock = rig.clock.add(const Duration(minutes: 5));
      rig.adapter.connections.last.send(
        sseEvent('reauthorize_required', <String, Object?>{
          'reason': 'token_expired',
        }),
      );
      await pumpEventQueue();

      expect(rig.refreshCalls, 1);
      expect(rig.adapter.opened, 2);
      expect(rig.states.whereType<RealtimeRetrying>(), isEmpty);
    });

    test('reauthorize_required nada más abrir: renueva pero espera el '
        'backoff', () async {
      final _Rig rig = _Rig();
      await rig.start();
      await rig.hello();
      rig.adapter.connections.last.send(
        sseEvent('reauthorize_required', <String, Object?>{
          'reason': 'session_invalid',
        }),
      );
      await pumpEventQueue();

      expect(rig.refreshCalls, 1);
      expect(rig.adapter.opened, 1);
      expect(rig.channel.state, isA<RealtimeRetrying>());
    });

    test(
      'si no se puede renovar el token, backoff en vez de reabrir',
      () async {
        final _Rig rig = _Rig(refreshResult: false);
        await rig.start();
        await rig.hello();
        rig.clock = rig.clock.add(const Duration(minutes: 5));
        rig.adapter.connections.last.send(
          sseEvent('reauthorize_required', <String, Object?>{
            'reason': 'token_expired',
          }),
        );
        await pumpEventQueue();

        expect(rig.adapter.opened, 1);
        expect(rig.channel.state, isA<RealtimeRetrying>());
      },
    );

    test('stream_ttl_s: renueva y reabre 30 s antes de que caduque', () async {
      final _Rig rig = _Rig();
      await rig.start();
      await rig.hello(ttl: 840);
      expect(rig.scheduler.pendingCount(const Duration(seconds: 810)), 1);

      rig.clock = rig.clock.add(const Duration(seconds: 810));
      await rig.fire(const Duration(seconds: 810));

      expect(rig.refreshCalls, 1);
      expect(rig.adapter.opened, 2);
      expect(rig.adapter.connections.first.wasCancelled, isTrue);
    });

    test('un ttl diminuto no renueva en bucle cerrado', () async {
      final _Rig rig = _Rig();
      await rig.start();
      await rig.hello(ttl: 10);
      expect(rig.scheduler.pendingCount(kRealtimeMinimumTokenWait), 1);
    });

    test(
      'pause cierra la conexión y no deja temporizadores; start reabre',
      () async {
        final _Rig rig = _Rig();
        await rig.start();
        await rig.hello();

        rig.channel.pause();
        await pumpEventQueue();
        expect(rig.channel.state, isA<RealtimeStopped>());
        expect(rig.adapter.connections.single.wasCancelled, isTrue);
        expect(rig.scheduler.pendingDelays, isEmpty);

        await rig.start();
        expect(rig.adapter.opened, 2);
      },
    );

    test('close es definitivo', () async {
      final _Rig rig = _Rig();
      await rig.start();
      rig.channel.close();
      rig.channel.start();
      await pumpEventQueue();
      expect(rig.adapter.opened, 1);
      expect(rig.adapter.connections.single.wasCancelled, isTrue);
    });
  });
}
