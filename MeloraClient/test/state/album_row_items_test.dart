// Lo que la fila de la vista única de álbum pasa a ser tras Download o Cancelar
// (portado de `applyDownloadResult`/`applyCancelResult` de M13, que vivían en
// ServerCatalogController): la fila refleja lo que el servidor ya dijo, sin
// volver a preguntar nada.

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/catalog_responses.dart';
import 'package:melora_client/data/api/downloads_responses.dart';
import 'package:melora_client/domain/track.dart' show Availability;
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/domain/user.dart' show Permission;
import 'package:melora_client/features/album/album_row_items.dart';
import 'package:melora_client/state/server_catalog_controller.dart'
    show trackListItemFromResponse;

import '../support/album_page_json.dart' show albumPageCatalogRow;

const Set<Permission> _permissions = <Permission>{Permission.downloadsRequest};

TrackListItem _row({
  List<String> actions = const <String>[],
  bool isLiked = false,
  String availability = 'not_available',
}) {
  final Map<String, dynamic> json = albumPageCatalogRow();
  json['availability'] = availability;
  json['available_actions'] = actions;
  json['user_state'] = <String, dynamic>{
    'is_liked': isLiked,
    'in_library': false,
  };
  json.remove('audio');
  return trackListItemFromResponse(TrackListItemResponse.fromJson(json));
}

RequestDownloadResponse _job(DownloadResult result, String state) =>
    RequestDownloadResponse(
      result: result,
      download: DownloadInfoResponse(
        jobId: 'job-1',
        trackId: 't-1',
        state: state,
        bytesDone: null,
        bytesTotal: null,
        percent: null,
        speedBps: null,
        etaS: null,
      ),
    );

TrackListDownloadSummary _summary({int queued = 0, int available = 0}) =>
    TrackListDownloadSummary(
      total: 1,
      available: available,
      downloading: 0,
      queued: queued,
      needsPick: 0,
      failed: 0,
      cancelled: 0,
    );

// El servidor sólo sirve `download` y `cancel_own_request` (SERVED_ACTIONS):
// ninguna fila optimista puede ofrecer estas, sea cual sea la disponibilidad.
void _expectNoUnservedActions(TrackListItem row) {
  for (final TrackAction unserved in <TrackAction>[
    TrackAction.retryDownload,
    TrackAction.reprioritise,
    TrackAction.like,
    TrackAction.unlike,
    TrackAction.play,
    TrackAction.addToPlaylist,
  ]) {
    expect(
      row.availableActions,
      isNot(contains(unserved)),
      reason: '$unserved',
    );
  }
}

void main() {
  group('albumItemAfterDownload', () {
    test('created: pasa a queued, sin barra inventada y con Cancelar', () {
      final TrackListItem row = albumItemAfterDownload(
        _row(actions: <String>['download']),
        _job(DownloadResult.created, 'queued'),
        _permissions,
      );
      expect(row.availability, Availability.queued);
      expect(row.downloadProgress, isNull, reason: 'D-37');
      expect(row.availableActions, contains(TrackAction.cancelDownload));
      _expectNoUnservedActions(row);
    });

    test('joined: ya había un job en marcha -> downloading', () {
      final TrackListItem row = albumItemAfterDownload(
        _row(),
        _job(DownloadResult.joined, 'downloading'),
        _permissions,
      );
      expect(row.availability, Availability.downloading);
      expect(row.availableActions, contains(TrackAction.cancelDownload));
      _expectNoUnservedActions(row);
    });

    test('already_in_pool: available, sin acciones que no se sirven', () {
      final TrackListItem row = albumItemAfterDownload(
        _row(),
        const RequestDownloadResponse(
          result: DownloadResult.alreadyInPool,
          track: null,
        ),
        _permissions,
      );
      expect(row.availability, Availability.available);
      expect(row.availableActions, isEmpty);
    });

    test('previous_failure_skipped: dice failed y no ofrece reintentar', () {
      final TrackListItem row = albumItemAfterDownload(
        _row(),
        _job(DownloadResult.previousFailureSkipped, 'failed'),
        _permissions,
      );
      expect(row.availability, Availability.failed);
      expect(row.availableActions, isEmpty);
    });

    test(
      'conserva el like anunciado (unlike si ya le gustaba); no lo inventa',
      () {
        final RequestDownloadResponse queued = _job(
          DownloadResult.created,
          'queued',
        );
        expect(
          albumItemAfterDownload(
            _row(actions: <String>['like']),
            queued,
            _permissions,
          ).availableActions,
          contains(TrackAction.like),
        );
        expect(
          albumItemAfterDownload(
            _row(actions: <String>['like'], isLiked: true),
            queued,
            _permissions,
          ).availableActions,
          contains(TrackAction.unlike),
        );
        expect(
          albumItemAfterDownload(_row(), queued, _permissions).availableActions,
          isNot(contains(TrackAction.like)),
        );
      },
    );

    test('reprioritise anunciado se conserva en queued; si no, no se gana', () {
      final RequestDownloadResponse queued = _job(
        DownloadResult.created,
        'queued',
      );
      expect(
        albumItemAfterDownload(
          _row(actions: <String>['reprioritize_own']),
          queued,
          _permissions,
        ).availableActions,
        contains(TrackAction.reprioritise),
      );
      expect(
        albumItemAfterDownload(_row(), queued, _permissions).availableActions,
        isNot(contains(TrackAction.reprioritise)),
      );
    });
  });

  group('albumItemAfterCancel', () {
    test('vuelve a notAvailable y conserva el like anunciado', () {
      final TrackListItem row = albumItemAfterCancel(
        _row(actions: <String>['like'], availability: 'queued'),
        _permissions,
      );
      expect(row.availability, Availability.notAvailable);
      expect(row.downloadProgress, isNull);
      expect(row.availableActions, contains(TrackAction.like));
      expect(row.availableActions, contains(TrackAction.download));
    });

    test('cancelar una fila ya likeada conserva unlike', () {
      final TrackListItem row = albumItemAfterCancel(
        _row(actions: <String>['like'], isLiked: true, availability: 'queued'),
        _permissions,
      );
      expect(row.availableActions, contains(TrackAction.unlike));
    });
  });

  group('summaryAfterAvailabilityChange', () {
    test('notAvailable -> queued: sube queued, total no cambia', () {
      final TrackListDownloadSummary summary = summaryAfterAvailabilityChange(
        summary: _summary(),
        from: Availability.notAvailable,
        to: Availability.queued,
      );
      expect(summary.total, 1);
      expect(summary.queued, 1);
      expect(summary.available, 0);
    });

    test(
      'queued -> available: el origen baja a 0, no sólo sube el destino',
      () {
        final TrackListDownloadSummary summary = summaryAfterAvailabilityChange(
          summary: _summary(queued: 1),
          from: Availability.queued,
          to: Availability.available,
        );
        expect(summary.queued, 0);
        expect(summary.available, 1);
        expect(summary.total, 1);
      },
    );

    test('queued -> notAvailable (cancelar): queued baja a 0', () {
      final TrackListDownloadSummary summary = summaryAfterAvailabilityChange(
        summary: _summary(queued: 1),
        from: Availability.queued,
        to: Availability.notAvailable,
      );
      expect(summary.queued, 0);
      expect(summary.total, 1);
    });
  });
}
