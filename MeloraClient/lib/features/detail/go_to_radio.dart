/// «Go to radio» desde el menú de una pista.
///
/// La radio no es instantánea: el `POST /me/radios` devuelve enseguida la fila
/// (con `is_filling`) y la pantalla de mix se abre ya, pintando «Building your
/// radio…» mientras el servidor la llena.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/routing/navigate.dart';
import '../../app/routing/routes.dart';
import '../../data/api/mixes_repository.dart';
import '../../domain/track_list.dart';
import '../../state/mixes_providers.dart';
import '../../state/playlists_controller.dart';
import '../../state/session_controller.dart';
import '../../state/toast_controller.dart';
import '../../ui/strings/app_strings.dart';

/// Radios con la petición en vuelo, por `tipo:id`. Se libera siempre, también
/// tras un error.
final Set<String> _radiosInFlight = <String>{};

/// Sólo las pistas de catálogo ofrecen la radio: una fila externa no tiene id
/// de catálogo a partir del que sembrarla.
bool canStartRadioFrom(TrackListItem item) =>
    !item.track.isExternal && item.track.artistId.isNotEmpty;

/// Pide la radio de una pista y abre su pantalla de mix.
Future<void> startRadioFromTrack(
  BuildContext context,
  WidgetRef ref,
  TrackListItem item,
) => startRadioFrom(
  context,
  ref,
  entryKind: RadioEntryKind.track,
  entryId: item.track.id,
);

/// Pide la radio sembrada en [entryKind]/[entryId] (pista, álbum o artista de
/// catálogo) y abre su pantalla de mix. Un fallo no navega y deja un aviso que
/// dice el motivo.
Future<void> startRadioFrom(
  BuildContext context,
  WidgetRef ref, {
  required RadioEntryKind entryKind,
  required String entryId,
}) async {
  final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
  final ToastController toast = ref.read(toastControllerProvider.notifier);
  if (baseUrl == null) {
    toast.show(AppStrings.radioStartFailed);
    return;
  }
  // Se toma antes del `await`: la fila puede haber salido de pantalla.
  final GoRouter router = GoRouter.of(context);
  final MixesRepository repository = ref.read(mixesRepositoryProvider);
  // La generación de sesión es la de `PlaylistsController`, que sube al cerrar
  // sesión: una respuesta que llega después no publica nada en la sesión
  // siguiente (R-c12).
  final PlaylistsController session = ref.read(
    playlistsControllerProvider.notifier,
  );
  final int generation = session.sessionGeneration;
  // Un segundo toque mientras la primera petición vuela no lanza otro POST ni
  // apila otra pantalla de mix (R-c5). La clave lleva la generación de sesión:
  // el toque de otro usuario sobre la misma entidad no se ignora.
  final String inFlightKey = '$generation:${entryKind.name}:$entryId';
  if (!_radiosInFlight.add(inFlightKey)) {
    return;
  }
  final MixesResult<MixSummary> result;
  try {
    // Respuesta inmediata en el propio gesto: la llamada puede tardar.
    toast.show(AppStrings.radioStarting);
    result = await repository.startRadio(
      baseUrl: baseUrl,
      entryKind: entryKind,
      entryId: entryId,
    );
  } finally {
    _radiosInFlight.remove(inFlightKey);
  }
  if (!session.isSessionCurrent(generation)) {
    return;
  }
  switch (result) {
    case MixesSuccess<MixSummary>(:final MixSummary value):
      toast.dismiss();
      if (context.mounted) {
        openScreen(context, ref, Routes.mix(value.id));
      } else {
        toast.showWithActions(AppStrings.radioReady, <ToastAction>[
          ToastAction(
            label: AppStrings.mixSaveOpen,
            onPressed: () => unawaited(router.push(Routes.mix(value.id))),
          ),
        ]);
      }
    case MixesFailure<MixSummary>(:final MixesErrorCode code):
      toast.show(switch (code) {
        MixesErrorCode.notFound => AppStrings.radioNotFound,
        MixesErrorCode.rateLimited => AppStrings.radioRateLimited,
        MixesErrorCode.radioDailyLimit => AppStrings.radioDailyLimit,
        // Un servidor anterior aún puede negar la radio sin vínculo: ya no se
        // le dice al usuario que vincule, es un fallo como cualquier otro.
        MixesErrorCode.radioUnavailable ||
        MixesErrorCode.network ||
        MixesErrorCode.unexpected ||
        MixesErrorCode.invalidResponse => AppStrings.radioStartFailed,
      });
  }
}
