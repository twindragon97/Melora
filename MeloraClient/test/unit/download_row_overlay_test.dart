// M19 C5: la superposición del almacén sobre una fila de lista mapea el
// `row_state` y usa el criterio único de progreso; no recalcula nada.

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/downloads_responses.dart';
import 'package:melora_client/data/api/search_responses.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/domain/user.dart' show Permission;
import 'package:melora_client/features/downloads/download_row_overlay.dart';
import 'package:melora_client/features/search/external_track_item.dart';
import 'package:melora_client/state/server_catalog_controller.dart';

import '../support/playlist_rows.dart';

const Set<Permission> _perms = <Permission>{Permission.downloadsRequest};

TrackListItem _item(Availability availability) => trackListItemFromResponse(
  buildPlaylistEntry('item-t1', 't1', availability: availability).row,
);

String _keyOf(TrackListItem item) => downloadRowKey(
  trackId: item.track.id,
  variantKey: item.track.variantKey,
  externalVideoId: null,
);

DownloadListRow _storeRow(
  TrackListItem item,
  DownloadRowState rowState, {
  double? percent,
  String state = 'downloading',
  String? phase,
}) => DownloadListRow(
  jobId: 'job-1',
  trackId: item.track.id,
  variantKey: item.track.variantKey,
  state: state,
  rowState: rowState,
  phase: phase,
  bytesDone: null,
  bytesTotal: null,
  percent: percent,
  speedBps: null,
  etaS: null,
  failureReason: null,
  failureClass: null,
  resolutionId: null,
  externalVideoId: null,
  displaySnapshot: null,
);

void main() {
  test('una fila downloading al 40 % en el almacén se pinta así', () {
    final TrackListItem item = _item(Availability.queued);
    final DownloadListRow row = _storeRow(
      item,
      DownloadRowState.downloading,
      percent: 40,
    );

    final TrackListItem shown = overlayDownloadState(
      item,
      rows: <String, DownloadListRow>{_keyOf(item): row},
      departed: const <String, String>{},
      permissions: _perms,
    );

    expect(shown.availability, Availability.downloading);
    expect(shown.downloadProgress?.determinateFraction, closeTo(0.4, 1e-9));
  });

  test('una fila salida con `available` se pinta disponible y sin barra', () {
    final TrackListItem item = trackListItemFromResponse(
      buildPlaylistEntry(
        'item-t1',
        't1',
        availability: Availability.downloading,
      ).row,
    );

    final TrackListItem shown = overlayDownloadState(
      item,
      rows: const <String, DownloadListRow>{},
      departed: <String, String>{_keyOf(item): 'available'},
      permissions: _perms,
    );

    expect(shown.availability, Availability.available);
    expect(shown.downloadProgress, isNull);
  });

  test('sin entrada en el almacén, la fila queda intacta', () {
    final TrackListItem item = _item(Availability.queued);

    final TrackListItem shown = overlayDownloadState(
      item,
      rows: const <String, DownloadListRow>{},
      departed: const <String, String>{},
      permissions: _perms,
    );

    expect(identical(shown, item), isTrue);
  });

  test('un estado de salida desconocido deja la fila como venía', () {
    final TrackListItem item = _item(Availability.queued);

    final TrackListItem shown = overlayDownloadState(
      item,
      rows: const <String, DownloadListRow>{},
      departed: <String, String>{_keyOf(item): 'algo_nuevo'},
      permissions: _perms,
    );

    expect(identical(shown, item), isTrue);
  });

  test('validando con percent 100 la barra es indeterminada', () {
    final TrackListItem item = _item(Availability.queued);
    final DownloadListRow row = _storeRow(
      item,
      DownloadRowState.downloading,
      percent: 100,
      state: 'validating',
    );

    final TrackListItem shown = overlayDownloadState(
      item,
      rows: <String, DownloadListRow>{_keyOf(item): row},
      departed: const <String, String>{},
      permissions: _perms,
    );

    expect(shown.availability, Availability.downloading);
    expect(shown.downloadProgress, isNotNull);
    expect(shown.downloadProgress?.determinateFraction, isNull);
  });

  test('una fila failed del almacén se pinta failed sin progreso', () {
    final TrackListItem item = _item(Availability.downloading);
    final DownloadListRow row = _storeRow(
      item,
      DownloadRowState.failed,
      state: 'failed',
    );

    final TrackListItem shown = overlayDownloadState(
      item,
      rows: <String, DownloadListRow>{_keyOf(item): row},
      departed: const <String, String>{},
      permissions: _perms,
    );

    expect(shown.availability, Availability.failed);
    expect(shown.downloadProgress, isNull);
  });

  group('filas externas (C6b)', () {
    final TrackListItem external = externalTrackListItem(
      ExternalTrackRow.fromJson(<String, dynamic>{
        'video_id': 'vid-1',
        'title': 'Fuera',
        'artists': <dynamic>['AC/DC'],
        'album_title': null,
        'duration_ms': null,
        'explicit': false,
      }),
    ).copyWith(availableActions: const <TrackAction>[TrackAction.download]);

    DownloadListRow externalStoreRow({String? trackId}) => DownloadListRow(
      jobId: 'job-x',
      trackId: trackId,
      variantKey: trackId == null ? null : 'vk',
      state: 'downloading',
      rowState: DownloadRowState.downloading,
      phase: null,
      bytesDone: null,
      bytesTotal: null,
      percent: 40,
      speedBps: null,
      etaS: null,
      failureReason: null,
      failureClass: null,
      resolutionId: null,
      externalVideoId: trackId == null ? 'vid-1' : null,
      displaySnapshot: null,
    );

    test('una externa con su video_id downloading al 40 % se superpone y '
        'deja de ofrecer Download', () {
      final TrackListItem shown = overlayDownloadState(
        external,
        rows: <String, DownloadListRow>{'external|vid-1': externalStoreRow()},
        departed: const <String, String>{},
        permissions: _perms,
      );

      expect(shown.availability, Availability.downloading);
      expect(shown.downloadProgress?.determinateFraction, closeTo(0.4, 1e-9));
      expect(shown.availableActions, isEmpty);
    });

    test('una externa que el servidor ya tiene como pista (track|…) casa por '
        'el índice video_id -> clave', () {
      final TrackListItem shown = overlayDownloadState(
        external,
        rows: <String, DownloadListRow>{
          'track|t-9|vk': externalStoreRow(trackId: 't-9'),
        },
        departed: const <String, String>{},
        permissions: _perms,
        externalKeys: const <String, String>{'vid-1': 'track|t-9|vk'},
      );

      expect(shown.availability, Availability.downloading);
      expect(shown.downloadProgress?.determinateFraction, closeTo(0.4, 1e-9));
    });

    test('sin índice, la pista local de otro video no casa', () {
      final TrackListItem shown = overlayDownloadState(
        external,
        rows: <String, DownloadListRow>{
          'track|t-9|vk': externalStoreRow(trackId: 't-9'),
        },
        departed: const <String, String>{},
        permissions: _perms,
      );

      expect(identical(shown, external), isTrue);
    });

    DownloadListRow failedStoreRow({String? trackId}) => DownloadListRow(
      jobId: 'job-x',
      trackId: trackId,
      variantKey: trackId == null ? null : 'vk',
      state: 'failed',
      rowState: DownloadRowState.failed,
      phase: null,
      bytesDone: null,
      bytesTotal: null,
      percent: null,
      speedBps: null,
      etaS: null,
      failureReason: null,
      failureClass: null,
      resolutionId: null,
      externalVideoId: 'vid-1',
      displaySnapshot: null,
    );

    test('failed con fila viva identificada ofrece Try again y no Download '
        '(C9e-4)', () {
      final TrackListItem failedOnPage = external.copyWith(
        availability: Availability.failed,
      );
      final TrackListItem shown = overlayDownloadState(
        failedOnPage,
        rows: <String, DownloadListRow>{
          'track|t-9|vk': failedStoreRow(trackId: 't-9'),
        },
        departed: const <String, String>{},
        permissions: _perms,
        externalKeys: const <String, String>{'vid-1': 'track|t-9|vk'},
      );

      expect(shown.availableActions, <TrackAction>[TrackAction.retryDownload]);
    });

    test('failed sin fila identificada ofrece Try again (C9e-4b)', () {
      final TrackListItem shown = overlayDownloadState(
        external.copyWith(availability: Availability.failed),
        rows: <String, DownloadListRow>{'external|vid-1': failedStoreRow()},
        departed: const <String, String>{},
        permissions: _perms,
      );

      expect(shown.availableActions, <TrackAction>[TrackAction.retryDownload]);
    });

    test('externalTrackListItem failed ofrece Try again, notAvailable '
        'Download (C9e-4b)', () {
      TrackListItem rowIn(String state) => externalTrackListItem(
        ExternalTrackRow.fromJson(<String, dynamic>{
          'video_id': 'vid-1',
          'title': 'Fuera',
          'artists': <dynamic>['AC/DC'],
          'album_title': null,
          'duration_ms': null,
          'explicit': false,
          'download_state': state,
        }),
      );

      expect(rowIn('failed').availableActions, <TrackAction>[
        TrackAction.retryDownload,
      ]);
      expect(rowIn('not_available').availableActions, <TrackAction>[
        TrackAction.download,
      ]);
    });

    test('la salida de la pista identificada manda sobre el removed viejo de '
        'external|vid', () {
      final TrackListItem shown = overlayDownloadState(
        // La página la trae en curso: sólo entonces `departed` la corrige.
        external.copyWith(availability: Availability.downloading),
        rows: const <String, DownloadListRow>{},
        departed: const <String, String>{
          'external|vid-1': 'downloading',
          'track|t-9|vk': 'available',
        },
        permissions: _perms,
        externalKeys: const <String, String>{'vid-1': 'track|t-9|vk'},
      );

      expect(shown.availability, Availability.available);
    });
  });

  group('regla f: departed sólo corrige un estado en curso de la página', () {
    test('(a) departed not_available y página available: manda la página', () {
      final TrackListItem item = _item(Availability.available);

      final TrackListItem shown = overlayDownloadState(
        item,
        rows: const <String, DownloadListRow>{},
        departed: <String, String>{_keyOf(item): 'not_available'},
        permissions: _perms,
      );

      expect(identical(shown, item), isTrue);
      expect(shown.availability, Availability.available);
    });

    test('(b) departed not_available y página en curso: manda departed', () {
      for (final Availability pageState in <Availability>[
        Availability.queued,
        Availability.matching,
        Availability.downloading,
        Availability.needsPick,
      ]) {
        final TrackListItem item = _item(pageState);

        final TrackListItem shown = overlayDownloadState(
          item,
          rows: const <String, DownloadListRow>{},
          departed: <String, String>{_keyOf(item): 'not_available'},
          permissions: _perms,
        );

        expect(
          shown.availability,
          Availability.notAvailable,
          reason: '$pageState',
        );
      }
    });

    test('(c) por lotes: sólo la fila terminal conserva la página', () {
      final TrackListItem terminal = _item(Availability.available);
      final TrackListItem inCourse = trackListItemFromResponse(
        buildPlaylistEntry(
          'item-t2',
          't2',
          availability: Availability.matching,
        ).row,
      );

      final List<TrackListItem> shown = <TrackListItem>[
        for (final TrackListItem item in <TrackListItem>[terminal, inCourse])
          overlayDownloadState(
            item,
            rows: const <String, DownloadListRow>{},
            departed: <String, String>{
              _keyOf(terminal): 'not_available',
              _keyOf(inCourse): 'not_available',
            },
            permissions: _perms,
          ),
      ];

      expect(shown[0].availability, Availability.available);
      expect(shown[1].availability, Availability.notAvailable);
    });
  });

  group('acciones recalculadas al cambiar la disponibilidad (R9-M1)', () {
    test('una local queued que el almacén pasa a available deja de ofrecer '
        'Cancel', () {
      final TrackListItem item = _item(Availability.queued).copyWith(
        availableActions: const <TrackAction>[TrackAction.cancelDownload],
      );

      final TrackListItem shown = overlayDownloadState(
        item,
        rows: const <String, DownloadListRow>{},
        departed: <String, String>{_keyOf(item): 'available'},
        permissions: _perms,
      );

      expect(shown.availability, Availability.available);
      expect(
        shown.availableActions,
        isNot(contains(TrackAction.cancelDownload)),
      );
    });

    test('una local notAvailable que pasa a downloading ofrece Cancel y no '
        'Download', () {
      final TrackListItem item = _item(
        Availability.notAvailable,
      ).copyWith(availableActions: const <TrackAction>[TrackAction.download]);
      final DownloadListRow row = _storeRow(
        item,
        DownloadRowState.downloading,
        percent: 10,
      );

      final TrackListItem shown = overlayDownloadState(
        item,
        rows: <String, DownloadListRow>{_keyOf(item): row},
        departed: const <String, String>{},
        permissions: _perms,
      );

      expect(shown.availableActions, contains(TrackAction.cancelDownload));
      expect(shown.availableActions, isNot(contains(TrackAction.download)));
    });

    test('una externa pedida en esta sesión (sin acciones) cuyo almacén dice '
        'failed ofrece Try again, y sin permiso no', () {
      final TrackListItem requested =
          externalTrackListItem(
            ExternalTrackRow.fromJson(<String, dynamic>{
              'video_id': 'vid-1',
              'title': 'Fuera',
              'artists': <dynamic>['AC/DC'],
              'album_title': null,
              'duration_ms': null,
              'explicit': false,
            }),
          ).copyWith(
            availability: Availability.queued,
            availableActions: const <TrackAction>[],
          );
      const DownloadListRow failed = DownloadListRow(
        jobId: 'job-x',
        trackId: null,
        variantKey: null,
        state: 'failed',
        rowState: DownloadRowState.failed,
        phase: null,
        bytesDone: null,
        bytesTotal: null,
        percent: null,
        speedBps: null,
        etaS: null,
        failureReason: null,
        failureClass: null,
        resolutionId: null,
        externalVideoId: 'vid-1',
        displaySnapshot: null,
      );
      final Map<String, DownloadListRow> rows = <String, DownloadListRow>{
        'external|vid-1': failed,
      };

      final TrackListItem withPermission = overlayDownloadState(
        requested,
        rows: rows,
        departed: const <String, String>{},
        permissions: _perms,
      );
      final TrackListItem withoutPermission = overlayDownloadState(
        requested,
        rows: rows,
        departed: const <String, String>{},
        permissions: const <Permission>{},
      );

      expect(withPermission.availableActions, <TrackAction>[
        TrackAction.retryDownload,
      ]);
      expect(withoutPermission.availableActions, isEmpty);
    });
  });
}
