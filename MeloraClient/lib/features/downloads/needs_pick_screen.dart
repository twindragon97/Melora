/// "Needs your pick": elegir la versión correcta de una canción, copiado de la
/// hoja `matching` del prototipo (M:L1345-1353).
///
/// `D-33`: cuando Melora no puede determinar con confianza suficiente qué
/// versión es la buena, **pregunta** en lugar de arriesgarse, porque la pool de
/// audio es global y una versión equivocada afectaría a todos.
///
/// La única diferencia con el prototipo también viene de `D-33`: el prototipo
/// enseñaba "98 %", "74 %", "81 %"; aquí la confianza sale **en banda** —High,
/// Medium, Low—. Un porcentaje daría una precisión falsa sobre una heurística.
///
/// Esto **no** es un reintento (`D-82` §1): la pista no ha fallado, espera una
/// decisión. Elegir no bloquea al resto de la cola.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/theme/app_colors.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../domain/download.dart';
import '../../state/catalog_controller.dart';
import '../../state/downloads_controller.dart';
import '../../state/toast_controller.dart';
import '../../ui/artwork_image.dart';
import '../../ui/empty_state.dart';
import '../../ui/melora_sheet.dart';
import '../../ui/strings/app_strings.dart';
import '../common/page_layout.dart';
import '../detail/detail_scaffold.dart';

/// Abre la selección de versión como hoja inferior, que es como la presenta el
/// prototipo móvil.
void showNeedsPickSheet(BuildContext context, WidgetRef ref, String trackId) {
  showMeloraSheet<void>(
    context: context,
    title: AppStrings.needsPickSheetTitle,
    subtitle: AppStrings.needsPickSheetSubtitle,
    children: _candidateRows(
      ref,
      trackId,
      onChosen: () => closeMeloraSheet(context),
    ),
  );
}

/// Filas de candidatos, compartidas por la hoja y por la ruta directa.
List<Widget> _candidateRows(
  WidgetRef ref,
  String trackId, {
  required VoidCallback onChosen,
}) {
  final List<MatchCandidate> candidates = ref
      .read(catalogControllerProvider.notifier)
      .candidatesOf(trackId);
  if (candidates.isEmpty) {
    return const <Widget>[
      EmptyState(
        icon: Icons.help_outline,
        title: AppStrings.needsPickNoCandidates,
        shell: MeloraShell.mobile,
      ),
    ];
  }
  return <Widget>[
    for (final MatchCandidate candidate in candidates)
      SheetRow(
        title: candidate.title,
        subtitle:
            '${candidate.artist} — ${candidate.album} · '
            '${AppStrings.trackDurationLabel(Duration(seconds: candidate.durationSeconds))}',
        leading: ArtworkImage(
          fallbackText: candidate.album,
          fallbackSeed: candidate.id,
          size: 44,
          radius: BorderRadius.circular(12),
          initialsFontSize: 14,
          gloss: CoverGloss.none,
        ),
        tag: _confidenceLabel(candidate.confidence),
        tagColor: _confidenceColor(candidate.confidence),
        onTap: () {
          ref
              .read(downloadsControllerProvider.notifier)
              .choosePick(trackId, candidate.id);
          ref
              .read(toastControllerProvider.notifier)
              .show(AppStrings.needsPickChosen);
          onChosen();
        },
      ),
  ];
}

/// Banda de confianza, **nunca** un porcentaje (`D-33`).
String _confidenceLabel(MatchConfidence confidence) =>
    AppStrings.needsPickConfidenceLabel(switch (confidence) {
      MatchConfidence.high => AppStrings.matchConfidenceHigh,
      MatchConfidence.medium => AppStrings.matchConfidenceMedium,
      MatchConfidence.low => AppStrings.matchConfidenceLow,
    });

/// Colores del prototipo: verde para la coincidencia buena, ámbar para las
/// dudosas (M:L1349-1351). La baja, que el prototipo no tenía, en rojo claro.
Color _confidenceColor(MatchConfidence confidence) => switch (confidence) {
  MatchConfidence.high => AppColors.success,
  MatchConfidence.medium => AppColors.warning,
  MatchConfidence.low => AppColors.errorLight,
};

/// La misma selección como pantalla, para llegar por deep link
/// (`/downloads/pick/:id`).
class NeedsPickScreen extends ConsumerWidget {
  const NeedsPickScreen({required this.trackId, super.key});

  final String trackId;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    ref.watch(catalogControllerProvider);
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
            const Row(
              children: <Widget>[
                RoundBackButton(),
                SizedBox(width: 12),
                Expanded(
                  child: Text(
                    AppStrings.needsPickTitle,
                    style: AppTypography.pageTitle,
                  ),
                ),
              ],
            ),
            const SizedBox(height: 20),
            const Text(
              AppStrings.needsPickSheetTitle,
              style: AppTypography.sheetTitle,
            ),
            const SizedBox(height: 6),
            Text(
              AppStrings.needsPickSheetSubtitle,
              style: AppTypography.body.copyWith(height: 1.5),
            ),
            const SizedBox(height: 16),
            ..._candidateRows(
              ref,
              trackId,
              onChosen: () {
                if (context.canPop()) {
                  context.pop();
                }
              },
            ),
          ],
        ),
      ),
    );
  }
}
