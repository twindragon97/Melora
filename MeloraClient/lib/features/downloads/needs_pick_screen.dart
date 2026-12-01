/// "Needs your pick": elegir la versión correcta de una canción, copiado de la
/// hoja `matching` del prototipo (M:L1345-1353) y del modal equivalente del
/// prototipo de escritorio (D:L1106-1112).
///
/// `D-33`: cuando Melora no puede determinar con confianza suficiente qué
/// versión es la buena, **pregunta** en lugar de arriesgarse, porque la pool de
/// audio es global y una versión equivocada afectaría a todos.
///
/// Las diferencias con el prototipo, todas de `D-110`:
///
/// - **La confianza sale en banda** —High, Medium, Low— y no como "98 %". Un
///   porcentaje daría una precisión falsa sobre una heurística cuyos pesos son
///   hipótesis sin calibrar (`D-60`), y el propio prototipo se contradecía
///   pintando 74 y 81 del mismo color.
/// - **El subtítulo es `artista — tipo · duración`.** El prototipo ponía el
///   bitrate, que no se sabe hasta descargar: es propiedad de la adquisición
///   (M13), no del matching. La duración sí se sabe y es lo que distingue un
///   estudio de un directo.
/// - **Hay "None of these"** (§13.3 punto 4) y un desplegable con las
///   descartadas y su motivo (§13.3 punto 3), que el prototipo no tenía. §5.2
///   los necesita: una pista bloqueada por palabra negativa tiene que seguir
///   siendo elegible a mano.
/// - **Se enseña por qué duda**, con el texto que el servidor ya guardó. Es lo
///   que de verdad ayuda a elegir, y no cuesta nada porque ya está escrito.
///
/// Esto **no** es un reintento (`D-82` §1): la pista no ha fallado, espera una
/// decisión. Elegir no bloquea al resto de la cola.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/theme/app_colors.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../data/api/matching_repository.dart';
import '../../data/api/matching_responses.dart';
import '../../state/catalog_controller.dart';
import '../../state/needs_pick_controller.dart';
import '../../state/toast_controller.dart';
import '../../ui/artwork_image.dart';
import '../../ui/empty_state.dart';
import '../../ui/melora_sheet.dart';
import '../../ui/strings/app_strings.dart';
import '../common/page_layout.dart';
import '../detail/detail_scaffold.dart';

/// Abre la selección de versión como hoja inferior, que es como la presenta el
/// prototipo móvil.
Future<void> showNeedsPickSheet(
  BuildContext context,
  WidgetRef ref,
  String trackId, {
  required String variantKey,
}) async {
  // Se pide **antes** de abrir la hoja: el servidor consulta YouTube Music
  // dentro de la petición y puede tardar varios segundos, y una hoja vacía
  // durante ese rato se lee como que no hay nada.
  await ref.read(needsPickControllerProvider.notifier).start(trackId);
  if (!context.mounted) {
    return;
  }
  // Sin esperar el cierre: quien llama a esta función no lo hacía antes.
  unawaited(_openPickSheetIfNeeded(context, ref, variantKey: variantKey));
}

/// Abre la hoja de elección de una resolución que ya existe: lo que hace pulsar
/// una fila "Needs your pick" de Descargas, que trae `resolution_id`. Completa
/// cuando la hoja ya se cerró o no llegó a abrirse.
Future<void> showNeedsPickSheetForResolution(
  BuildContext context,
  WidgetRef ref, {
  required String resolutionId,
  required String? trackId,
  required String? variantKey,
  bool requestDownloadOnChoice = true,
}) async {
  await ref
      .read(needsPickControllerProvider.notifier)
      .startFromResolution(resolutionId, trackId: trackId);
  if (!context.mounted) {
    return;
  }
  await _openPickSheetIfNeeded(
    context,
    ref,
    variantKey: variantKey,
    requestDownloadOnChoice: requestDownloadOnChoice,
  );
}

Future<void> _openPickSheetIfNeeded(
  BuildContext context,
  WidgetRef ref, {
  required String? variantKey,
  bool requestDownloadOnChoice = true,
}) async {
  final NeedsPickState estado = ref.read(needsPickControllerProvider);
  if (estado.status != NeedsPickStatus.needsChoice) {
    ref
        .read(toastControllerProvider.notifier)
        .show(needsPickMessageFor(estado));
    return;
  }

  // "We found several versions" delante de **una** seria mentira, y es el caso
  // normal: la mayoria de las preguntas no son un empate entre dos grabaciones,
  // son una sola candidata con algo flojo. Lo vio el owner en la build de
  // Windows.
  final bool varias = estado.candidates.length > 1;
  await showMeloraSheet<void>(
    context: context,
    title: varias
        ? AppStrings.needsPickSheetTitle
        : AppStrings.needsPickSheetTitleOne,
    subtitle: varias
        ? AppStrings.needsPickSheetSubtitle
        : AppStrings.needsPickSheetSubtitleOne,
    // Dentro de un `Consumer` y no evaluado aqui: `showMeloraSheet` recibe
    // una **lista de widgets ya construida**, asi que llamar a `_pickBody`
    // directamente le daba una foto fija. El `ref.watch` de dentro no
    // reconstruia nada, y por eso pulsar «Show N rejected versions»
    // cambiaba el estado y no pasaba nada en pantalla. Lo encontro el owner
    // probando la app.
    children: <Widget>[
      Consumer(
        builder: (BuildContext _, WidgetRef sheetRef, Widget? _) => Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          mainAxisSize: MainAxisSize.min,
          children: _pickBody(
            // El `context` de fuera, no el del `Consumer`: es el mismo que ya
            // usa `closeMeloraSheet` dos líneas más abajo, y pedir la
            // descarga tras elegir necesita uno que siga vivo mientras la hoja
            // se cierra.
            context,
            sheetRef,
            variantKey: variantKey,
            requestDownloadOnChoice: requestDownloadOnChoice,
            onDone: () => closeMeloraSheet(context),
          ),
        ),
      ),
    ],
  );
}

/// Qué decir cuando la hoja no se llega a abrir.
///
/// Cada caso tiene su frase porque significan cosas distintas y la acción del
/// usuario es distinta: ante "se identificó sola" no hay nada que hacer, ante
/// "no tienes permiso" tampoco, y ante un fallo de red sí.
/// Publica porque el cable de «pulsar descargar» (`detail_scaffold.dart`)
/// necesita decir exactamente lo mismo: dos textos distintos para el mismo
/// estado serian dos verdades distintas.
String needsPickMessageFor(NeedsPickState estado) {
  if (estado.status == NeedsPickStatus.settled) {
    // Por el `state` del servidor y no por «no hay que preguntar» (`CR-4`):
    // `no_candidates`, `transient_failure` e `insufficient_metadata` también
    // llegan sin pregunta, y decir «la he identificado» en esos tres casos es
    // mentir. Para el transitorio, además, escondía que reintentar sí sirve.
    return switch (estado.serverState) {
      'resolved_auto' => AppStrings.needsPickResolvedOnItsOwn,
      'no_candidates' => AppStrings.needsPickNothingFound,
      'transient_failure' => AppStrings.needsPickTryAgain,
      'insufficient_metadata' => AppStrings.needsPickNotEnoughInfo,
      'expired' => AppStrings.needsPickExpired,
      'dismissed' => AppStrings.needsPickAlreadyDismissed,
      'resolved_manual' => AppStrings.needsPickAlreadyChosen,
      // Una elección recién hecha no trae `serverState`, y tampoco lo necesita:
      // el toast de la elección ya dijo lo que pasó.
      _ => AppStrings.needsPickResolvedOnItsOwn,
    };
  }
  return switch (estado.error) {
    MatchingErrorCode.forbidden => AppStrings.needsPickNotAllowed,
    MatchingErrorCode.versionTakenByOtherTrack =>
      AppStrings.needsPickVersionTaken,
    MatchingErrorCode.notFound => AppStrings.needsPickNoCandidates,
    MatchingErrorCode.unavailable ||
    MatchingErrorCode.network => AppStrings.needsPickServerUnreachable,
    _ => AppStrings.needsPickFailed,
  };
}

/// El cuerpo de la elección, compartido por la hoja y por la pantalla.
///
/// [variantKey] es `null` solo en el camino de deep link
/// (`NeedsPickScreen`): ahí no hay fila completa de la que sacarlo, solo el
/// `trackId` de la URL, y sin él no se puede pedir la descarga tras elegir
/// (`_choose` lo trata como fallo en vez de mandar una clave vacía).
List<Widget> _pickBody(
  BuildContext context,
  WidgetRef ref, {
  required String? variantKey,
  required VoidCallback onDone,
  bool requestDownloadOnChoice = true,
}) {
  final NeedsPickState estado = ref.watch(needsPickControllerProvider);
  if (estado.candidates.isEmpty) {
    return const <Widget>[
      EmptyState(
        icon: Icons.help_outline,
        title: AppStrings.needsPickNoCandidates,
        shell: MeloraShell.mobile,
      ),
    ];
  }

  return <Widget>[
    for (final MatchCandidateResponse candidate in estado.candidates)
      _candidateRow(
        context,
        ref,
        candidate,
        variantKey: variantKey,
        requestDownloadOnChoice: requestDownloadOnChoice,
        onDone: onDone,
      ),
    const SizedBox(height: 4),
    _NoneOfTheseButton(
      variantKey: variantKey,
      requestDownloadOnChoice: requestDownloadOnChoice,
      onDone: onDone,
    ),
    if (estado.discarded.isNotEmpty)
      _DiscardedSection(
        estado: estado,
        variantKey: variantKey,
        requestDownloadOnChoice: requestDownloadOnChoice,
        onDone: onDone,
      ),
  ];
}

Widget _candidateRow(
  BuildContext context,
  WidgetRef ref,
  MatchCandidateResponse candidate, {
  required String? variantKey,
  required VoidCallback onDone,
  required bool requestDownloadOnChoice,
}) {
  return Column(
    crossAxisAlignment: CrossAxisAlignment.start,
    children: <Widget>[
      SheetRow(
        title: candidate.title,
        subtitle: _subtitleOf(candidate),
        leading: ArtworkImage(
          fallbackText: candidate.albumTitle ?? candidate.title,
          fallbackSeed: candidate.videoId,
          size: 44,
          radius: BorderRadius.circular(12),
          initialsFontSize: 14,
          gloss: CoverGloss.none,
        ),
        tag: _bandLabel(candidate.band),
        tagColor: _bandColor(candidate.band),
        onTap: () => _choose(
          context,
          ref,
          candidate.videoId,
          variantKey: variantKey,
          requestDownloadOnChoice: requestDownloadOnChoice,
          onDone: onDone,
        ),
      ),
      // El porqué, debajo y en pequeño. Es lo que convierte "Medium" en algo
      // accionable: sin esto, la banda es una etiqueta sin contenido.
      if (candidate.degradations.isNotEmpty)
        Padding(
          padding: const EdgeInsets.only(left: 57, right: 12, bottom: 10),
          child: Text(
            AppStrings.needsPickDegradations(candidate.degradations),
            style: AppTypography.caption.copyWith(color: AppColors.textMuted),
          ),
        ),
    ],
  );
}

/// `artista — tipo · duración` (`D-110` punto 5).
///
/// El tipo se omite cuando el proveedor **no lo dijo** (`isOfficialAudio ==
/// null`), en vez de inventar un "Video" que no consta. Antes no podía: el
/// servidor mandaba un booleano que colapsaba «no se sabe» con «no es oficial»,
/// así que este comentario prometía algo que el contrato había destruido
/// (`CR-3`). La duración también puede faltar —el estante de vídeos no siempre
/// la da— y entonces se cae el segmento, no la línea.
String _subtitleOf(MatchCandidateResponse candidate) {
  final List<String> partes = <String>[
    if (candidate.artists.isNotEmpty) candidate.artists.join(', '),
  ];
  final String cabecera = partes.isEmpty ? '' : partes.first;
  final List<String> cola = <String>[
    if (candidate.isOfficialAudio != null)
      candidate.isOfficialAudio!
          ? AppStrings.needsPickOfficialAudio
          : AppStrings.needsPickVideo,
    if (candidate.durationSeconds != null)
      AppStrings.trackDurationLabel(
        Duration(seconds: candidate.durationSeconds!),
      ),
  ];
  final String resto = cola.join(' · ');
  if (cabecera.isEmpty) {
    return resto;
  }
  return '$cabecera — $resto';
}

/// Elige una versión y, si la elección confirma una identidad nueva, pide la
/// descarga de verdad -- el mismo paso que `_identifyThenDownload`
/// (`detail_scaffold.dart`) hace tras `resolved_auto`.
///
/// Antes esta función se paraba en "elegida" sin pedir nada: el toast
/// `needsPickChosen` ("Version chosen. Downloading now.") afirmaba una
/// solicitud que nadie había mandado, el mismo hallazgo que M13 cerró para el
/// botón Download. Es el camino por el que el owner prueba "Needs your pick",
/// así que elegir a mano no podía seguir sin descargar nada.
Future<void> _choose(
  BuildContext context,
  WidgetRef ref,
  String? videoId, {
  required String? variantKey,
  required VoidCallback onDone,
  bool requestDownloadOnChoice = true,
}) async {
  final bool? aceptado = await ref
      .read(needsPickControllerProvider.notifier)
      .choose(videoId);
  // `null`: el resultado se descartó (otra pista u otra sesión); lo que hay en
  // pantalla ya no es lo que se eligió, así que ni se avisa ni se cierra.
  if (aceptado == null || !context.mounted) {
    return;
  }
  final NeedsPickState estado = ref.read(needsPickControllerProvider);

  if (!aceptado) {
    ref
        .read(toastControllerProvider.notifier)
        .show(needsPickMessageFor(estado));
    // Un expediente caducado no tiene nada más que elegir: la hoja se cierra.
    if (estado.status == NeedsPickStatus.settled) {
      onDone();
    }
    return;
  }

  if (videoId == null || estado.error == MatchingErrorCode.notPending) {
    // "None of these" no confirma ninguna identidad: no hay nada que pedir.
    // Y si alguien ya eligió desde otro dispositivo, la decisión no es
    // nuestra -- pedir aquí duplicaría una solicitud que ese otro cliente ya
    // hizo (o hará).
    ref
        .read(toastControllerProvider.notifier)
        .show(
          estado.error == MatchingErrorCode.notPending
              // No es un error: la decisión está tomada, y decir "elegida"
              // sería mentir sobre quién.
              ? AppStrings.needsPickAlreadyDecided
              : AppStrings.needsPickDismissed,
        );
    onDone();
    return;
  }

  if (!requestDownloadOnChoice) {
    // Expediente de importación o enlace de canción: el servidor materializa la
    // pista, rellena las filas y, si la importación pedía descargar, la añade
    // al lote (ADR-0032 §3). Pedir aquí una descarga duplicaría ese trabajo, y
    // el enlace de canción no descarga nunca (D-282.2).
    ref
        .read(toastControllerProvider.notifier)
        .show(AppStrings.needsPickChosenByServer);
    onDone();
    return;
  }

  final String? trackId = estado.trackId;
  if (trackId == null || variantKey == null) {
    // No debería pasar por la hoja ni por la pantalla con fila completa: el
    // estado ya fijó `trackId` para aceptar la elección, y `variantKey` solo
    // falta en el deep link cuando el catálogo no conoce todavía la pista.
    // Sea cual sea el motivo, mandar una clave vacía sería peor que decir que
    // falló.
    ref
        .read(toastControllerProvider.notifier)
        .show(AppStrings.downloadRequestFailed);
    onDone();
    return;
  }
  if (!context.mounted) {
    return;
  }
  await requestRealDownload(
    context,
    ref,
    trackId: trackId,
    variantKey: variantKey,
    title: estado.targetTitle,
  );
  onDone();
}

/// Banda, **nunca** un porcentaje (`D-33`).
String _bandLabel(MatchBand band) =>
    AppStrings.needsPickConfidenceLabel(switch (band) {
      MatchBand.high => AppStrings.matchConfidenceHigh,
      MatchBand.medium => AppStrings.matchConfidenceMedium,
      MatchBand.low => AppStrings.matchConfidenceLow,
    });

/// Colores del prototipo: verde para la coincidencia buena, ámbar para las
/// dudosas (M:L1349-1351). La baja, que el prototipo no tenía, en rojo claro.
Color _bandColor(MatchBand band) => switch (band) {
  MatchBand.high => AppColors.success,
  MatchBand.medium => AppColors.warning,
  MatchBand.low => AppColors.errorLight,
};

/// "None of these" (§13.3 punto 4), que el prototipo no tenía.
class _NoneOfTheseButton extends ConsumerWidget {
  const _NoneOfTheseButton({
    required this.variantKey,
    required this.requestDownloadOnChoice,
    required this.onDone,
  });

  final String? variantKey;
  final bool requestDownloadOnChoice;
  final VoidCallback onDone;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    return Align(
      alignment: Alignment.centerLeft,
      child: TextButton(
        onPressed: () => _choose(
          context,
          ref,
          null,
          variantKey: variantKey,
          requestDownloadOnChoice: requestDownloadOnChoice,
          onDone: onDone,
        ),
        child: Text(
          AppStrings.needsPickNoneOfThese,
          style: AppTypography.body.copyWith(color: AppColors.textMuted),
        ),
      ),
    );
  }
}

/// Las descartadas, tras un desplegable **cerrado** (`D-110` punto 4).
///
/// **Y son elegibles.** §5.2 lo exige con todas las letras —«un candidato
/// bloqueado por palabra negativa sigue siendo elegible a mano»— y D-110 punto
/// 4 lo repite. La primera versión decía lo contrario a 230 líneas del
/// docstring de este mismo fichero, que ya lo pedía (`CR-2`), y el servidor
/// además las habría rechazado con un `422`.
///
/// El razonamiento de aquella versión —«el filtro duro ya dijo por qué no
/// encajan»— es justo el que no vale: el desplegable existe **para el caso en
/// que el filtro se equivocó**. Quien está mirando las dos grabaciones sabe más
/// que una heurística con los umbrales sin calibrar (D-60).
///
/// Van en gris y con su motivo delante, que es la diferencia honesta: se
/// ofrecen, pero se dice por qué Melora no las quería.
class _DiscardedSection extends ConsumerWidget {
  const _DiscardedSection({
    required this.estado,
    required this.variantKey,
    required this.requestDownloadOnChoice,
    required this.onDone,
  });

  final NeedsPickState estado;
  final String? variantKey;
  final bool requestDownloadOnChoice;
  final VoidCallback onDone;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        TextButton(
          onPressed: ref
              .read(needsPickControllerProvider.notifier)
              .toggleDiscarded,
          child: Text(
            AppStrings.needsPickDiscardedToggle(
              estado.discarded.length,
              expanded: estado.discardedExpanded,
            ),
            style: AppTypography.body.copyWith(color: AppColors.textMuted),
          ),
        ),
        if (estado.discardedExpanded)
          for (final MatchCandidateResponse candidate in estado.discarded)
            Opacity(
              opacity: 0.7,
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: <Widget>[
                  SheetRow(
                    title: candidate.title,
                    subtitle: _subtitleOf(candidate),
                    leading: ArtworkImage(
                      fallbackText: candidate.albumTitle ?? candidate.title,
                      fallbackSeed: candidate.videoId,
                      size: 44,
                      radius: BorderRadius.circular(12),
                      initialsFontSize: 14,
                      gloss: CoverGloss.none,
                    ),
                    // La versión ya asignada a otra canción no se ofrece: el
                    // servidor la rechazaría. Las de filtro siguen eligibles.
                    onTap:
                        candidate.discardReason ==
                            AppStrings.needsPickTakenByOtherTrack
                        ? null
                        : () => _choose(
                            context,
                            ref,
                            candidate.videoId,
                            variantKey: variantKey,
                            requestDownloadOnChoice: requestDownloadOnChoice,
                            onDone: onDone,
                          ),
                  ),
                  Padding(
                    padding: const EdgeInsets.only(
                      left: 57,
                      right: 12,
                      bottom: 10,
                    ),
                    child: Text(
                      AppStrings.needsPickDiscardReason(
                        candidate.discardReason ?? '',
                      ),
                      style: AppTypography.caption.copyWith(
                        color: AppColors.textMuted,
                      ),
                    ),
                  ),
                ],
              ),
            ),
      ],
    );
  }
}

/// La misma selección como pantalla, para llegar por deep link
/// (`/downloads/pick/:id`).
class NeedsPickScreen extends ConsumerStatefulWidget {
  const NeedsPickScreen({required this.trackId, super.key});

  final String trackId;

  @override
  ConsumerState<NeedsPickScreen> createState() => _NeedsPickScreenState();
}

class _NeedsPickScreenState extends ConsumerState<NeedsPickScreen> {
  @override
  void initState() {
    super.initState();
    // `microtask` porque `initState` no puede modificar providers mientras el
    // árbol se construye.
    Future<void>.microtask(
      () =>
          ref.read(needsPickControllerProvider.notifier).start(widget.trackId),
    );
  }

  @override
  Widget build(BuildContext context) {
    final NeedsPickState estado = ref.watch(needsPickControllerProvider);
    // El deep link solo trae el `trackId` de la URL, no la fila completa: se
    // busca en el catálogo ya cargado. Si la pista no está (playlists mock de
    // M0, o catálogo aún no observado), `_choose` lo trata como fallo en vez
    // de pedir con una clave vacía.
    final String? variantKey = ref
        .read(catalogControllerProvider.notifier)
        .trackById(widget.trackId)
        ?.variantKey;
    return Scaffold(
      backgroundColor: AppColors.app,
      body: SafeArea(
        child: ListView(
          padding: const EdgeInsets.fromLTRB(
            pageSideGap,
            pageTopGap,
            pageSideGap,
            pageBottomGap,
          ),
          children: <Widget>[
            Row(
              children: <Widget>[
                const RoundBackButton(),
                const SizedBox(width: 12),
                Expanded(
                  child: Text(
                    AppStrings.needsPickTitle,
                    style: AppTypography.pageTitle,
                  ),
                ),
              ],
            ),
            const SizedBox(height: 20),
            if (estado.status == NeedsPickStatus.resolving)
              const Padding(
                padding: EdgeInsets.symmetric(vertical: 40),
                child: Center(child: CircularProgressIndicator()),
              )
            else if (estado.status != NeedsPickStatus.needsChoice)
              EmptyState(
                icon: Icons.help_outline,
                title: needsPickMessageFor(estado),
                shell: MeloraShell.mobile,
              )
            else ...<Widget>[
              Text(
                estado.candidates.length > 1
                    ? AppStrings.needsPickSheetTitle
                    : AppStrings.needsPickSheetTitleOne,
                style: AppTypography.sheetTitle,
              ),
              const SizedBox(height: 6),
              Text(
                estado.candidates.length > 1
                    ? AppStrings.needsPickSheetSubtitle
                    : AppStrings.needsPickSheetSubtitleOne,
                style: AppTypography.body.copyWith(height: 1.5),
              ),
              const SizedBox(height: 16),
              ..._pickBody(
                context,
                ref,
                variantKey: variantKey,
                onDone: () {
                  if (context.canPop()) {
                    context.pop();
                  }
                },
              ),
            ],
          ],
        ),
      ),
    );
  }
}
