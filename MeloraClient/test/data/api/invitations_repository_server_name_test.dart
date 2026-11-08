/// El servidor omite `server_name` si no tiene `MELORA_SERVER_NAME`
/// (contrato: opcional). La vista previa sigue siendo válida y la etiqueta
/// sale de la URL del servidor.
library;

import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/invitation_preview.dart';
import 'package:melora_client/data/api/invitations_repository.dart';

class _JsonAdapter implements HttpClientAdapter {
  _JsonAdapter(this.body);

  final Map<String, dynamic> body;

  @override
  void close({bool force = false}) {}

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async => ResponseBody.fromString(
    jsonEncode(body),
    200,
    headers: <String, List<String>>{
      Headers.contentTypeHeader: <String>[Headers.jsonContentType],
    },
  );
}

Future<InvitationPreviewResult> _preview(
  Map<String, dynamic> body,
  String baseUrl,
) {
  final Dio dio = Dio()..httpClientAdapter = _JsonAdapter(body);
  return DioInvitationsRepository(
    dio,
  ).preview(baseUrl: baseUrl, code: '01HZX3K9M4N7P2Q5R8S6T0V1WA');
}

void main() {
  const Map<String, dynamic> withoutServerName = <String, dynamic>{
    'valid': true,
    'offered_role': 'listener',
    'inviter_display_name': 'joel',
  };

  test('sin server_name es válido y usa el host de la URL', () async {
    final InvitationPreviewResult result = await _preview(
      withoutServerName,
      'http://10.0.2.2:8000',
    );

    expect(result, isA<InvitationPreviewValid>());
    final InvitationPreviewValid valid = result as InvitationPreviewValid;
    expect(valid.serverName, '10.0.2.2');
    expect(valid.inviterDisplayName, 'joel');
    expect(valid.offeredRole, InvitationRole.listener);
  });

  test('con server_name se queda con el del servidor', () async {
    final InvitationPreviewResult result = await _preview(<String, dynamic>{
      ...withoutServerName,
      'server_name': 'music.melora.io',
    }, 'http://10.0.2.2:8000');

    expect((result as InvitationPreviewValid).serverName, 'music.melora.io');
  });

  test('valid sin invitador sigue siendo un fallo de contrato', () async {
    final InvitationPreviewResult result = await _preview(<String, dynamic>{
      'valid': true,
      'offered_role': 'listener',
    }, 'http://10.0.2.2:8000');

    expect(result, isA<InvitationPreviewFailure>());
  });
}
