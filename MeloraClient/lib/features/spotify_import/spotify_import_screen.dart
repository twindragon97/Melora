/// Importación de playlists de Spotify (`m0-client-architecture.md` §9.1 #25,
/// bloque B7c).
///
/// `D-30`: el flujo es URL → metadatos → **vista previa** → confirmar →
/// resolver contra YouTube Music → importar → resumen final. La vista previa
/// existe para que el usuario vea qué va a importar **antes** de hacerlo.
///
/// `D-31`: lo importado es una **copia**, no una sincronización continua. La
/// opción "Download missing tracks" viene **activada por defecto**, y se puede
/// desmarcar si solo se quiere la estructura de la playlist.
///
/// `D-40`: este mecanismo se apoya en superficies no documentadas de Spotify y
/// **puede romperse**. Cuando pase, hay que decirlo claramente: nunca fallar en
/// silencio ni crear una playlist incompleta como si todo hubiera ido bien.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/theme/app_colors.dart';
import '../../app/theme/app_spacing.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../domain/spotify_import.dart';
import '../../state/import_controller.dart';
import '../../ui/artwork_image.dart';
import '../../ui/error_state.dart';
import '../../ui/ghost_button.dart';
import '../../ui/loading_state.dart';
import '../../ui/melora_text_field.dart';
import '../../ui/melora_toggle.dart';
import '../../ui/primary_button.dart';
import '../../ui/section_header.dart';
import '../../ui/strings/app_strings.dart';

class SpotifyImportScreen extends ConsumerStatefulWidget {
  const SpotifyImportScreen({super.key});

  @override
  ConsumerState<SpotifyImportScreen> createState() =>
      _SpotifyImportScreenState();
}

class _SpotifyImportScreenState extends ConsumerState<SpotifyImportScreen> {
  final TextEditingController _url = TextEditingController();

  @override
  void dispose() {
    _url.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final SpotifyImportState state = ref.watch(importControllerProvider);
    final ImportController controller = ref.read(
      importControllerProvider.notifier,
    );

    return Scaffold(
      appBar: AppBar(title: const Text(AppStrings.spotifyImportTitle)),
      body: SafeArea(
        child: Padding(
          padding: const EdgeInsets.all(AppSpacing.lg),
          child: switch (state.phase) {
            SpotifyImportPhase.idle => _UrlForm(
              controller: _url,
              onSubmit: () => controller.submitUrl(_url.text.trim()),
            ),
            SpotifyImportPhase.fetching => const LoadingState(lineCount: 4),
            SpotifyImportPhase.preview => _Preview(state: state),
            SpotifyImportPhase.importing => _Importing(state: state),
            SpotifyImportPhase.done => _Summary(state: state),
            // El proveedor caído se dice, no se disimula (`D-40`).
            SpotifyImportPhase.providerUnavailable => Center(
              child: ErrorState(
                icon: Icons.cloud_off,
                title: AppStrings.spotifyImportUnavailable,
                message: state.errorMessage,
                shell: MeloraShell.mobile,
                onRetry: controller.reset,
              ),
            ),
          },
        ),
      ),
    );
  }
}

class _UrlForm extends StatelessWidget {
  const _UrlForm({required this.controller, required this.onSubmit});

  final TextEditingController controller;
  final VoidCallback onSubmit;

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        MeloraTextField(
          label: AppStrings.spotifyImportUrlHint,
          controller: controller,
          autofocus: true,
        ),
        const SizedBox(height: AppSpacing.lg),
        PrimaryButton(
          label: AppStrings.spotifyImportFetch,
          shell: MeloraShell.mobile,
          onPressed: onSubmit,
        ),
      ],
    );
  }
}

class _Preview extends ConsumerWidget {
  const _Preview({required this.state});

  final SpotifyImportState state;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final SpotifyImportPreview? preview = state.preview;
    if (preview == null) {
      return const SizedBox.shrink();
    }
    final ImportController controller = ref.read(
      importControllerProvider.notifier,
    );

    return ListView(
      children: <Widget>[
        Row(
          children: <Widget>[
            ArtworkImage(
              artworkId: preview.artworkId,
              fallbackSeed: preview.sourceUrl,
              fallbackText: preview.playlistName,
              size: AppSpacing.profileAvatarSize,
            ),
            const SizedBox(width: AppSpacing.lg),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: <Widget>[
                  Text(
                    preview.playlistName,
                    style: AppTypography.sectionTitle,
                  ),
                  Text(preview.ownerName, style: AppTypography.rowSubtitle),
                  Text(
                    AppStrings.playlistTrackCountLabel(preview.trackCount),
                    style: AppTypography.caption,
                  ),
                ],
              ),
            ),
          ],
        ),
        const SizedBox(height: AppSpacing.xl),
        Row(
          children: <Widget>[
            const Expanded(
              child: Text(
                AppStrings.spotifyImportDownloadMissing,
                style: AppTypography.body,
              ),
            ),
            MeloraToggle(
              value: state.downloadMissingTracks,
              onChanged: controller.setDownloadMissingTracks,
            ),
          ],
        ),
        const SizedBox(height: AppSpacing.xl),
        PrimaryButton(
          label: AppStrings.spotifyImportConfirm,
          shell: MeloraShell.mobile,
          onPressed: controller.confirmImport,
        ),
        const SizedBox(height: AppSpacing.md),
        GhostButton(
          label: AppStrings.cancel,
          shell: MeloraShell.mobile,
          onPressed: controller.cancel,
        ),
      ],
    );
  }
}

class _Importing extends StatelessWidget {
  const _Importing({required this.state});

  final SpotifyImportState state;

  @override
  Widget build(BuildContext context) {
    final int total = state.preview?.trackCount ?? 0;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: <Widget>[
        Text(
          AppStrings.spotifyImportResolving(state.resolvedCount, total),
          style: AppTypography.body,
        ),
        const SizedBox(height: AppSpacing.lg),
        LinearProgressIndicator(
          value: total == 0 ? null : state.resolvedCount / total,
          backgroundColor: AppColors.surfaceSunken,
        ),
      ],
    );
  }
}

/// Resumen final (`D-30`): encontradas, descargadas, ya existentes,
/// pendientes, las que necesitan selección y las fallidas. Cada número tiene
/// un significado distinto y por eso se enseñan por separado.
class _Summary extends ConsumerWidget {
  const _Summary({required this.state});

  final SpotifyImportState state;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final SpotifyImportSummary? summary = state.summary;
    if (summary == null) {
      return const SizedBox.shrink();
    }

    return ListView(
      children: <Widget>[
        const SectionHeader(title: AppStrings.spotifyImportSummaryTitle),
        const SizedBox(height: AppSpacing.md),
        _SummaryRow(
          label: AppStrings.spotifyImportFound,
          value: summary.found,
        ),
        _SummaryRow(
          label: AppStrings.spotifyImportDownloaded,
          value: summary.downloaded,
        ),
        _SummaryRow(
          label: AppStrings.spotifyImportAlreadyPresent,
          value: summary.alreadyPresent,
        ),
        _SummaryRow(
          label: AppStrings.spotifyImportPending,
          value: summary.pending,
        ),
        _SummaryRow(
          label: AppStrings.needsPickTitle,
          value: summary.needsPick,
        ),
        _SummaryRow(
          label: AppStrings.spotifyImportFailed,
          value: summary.failed,
        ),
        const SizedBox(height: AppSpacing.xl),
        PrimaryButton(
          label: AppStrings.close,
          shell: MeloraShell.mobile,
          onPressed: () {
            ref.read(importControllerProvider.notifier).reset();
            context.pop();
          },
        ),
      ],
    );
  }
}

class _SummaryRow extends StatelessWidget {
  const _SummaryRow({required this.label, required this.value});

  final String label;
  final int value;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: AppSpacing.xs),
      child: Row(
        mainAxisAlignment: MainAxisAlignment.spaceBetween,
        children: <Widget>[
          Text(label, style: AppTypography.body),
          Text('$value', style: AppTypography.rowTitle),
        ],
      ),
    );
  }
}
