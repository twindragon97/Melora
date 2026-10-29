/// Importación de playlists de Spotify (`m0-client-architecture.md` §9.1 #25).
///
/// El prototipo móvil no dibuja esta pantalla: solo la tarjeta de Search que
/// lleva a ella. Se compone con las piezas del prototipo —cabecera de
/// subvista, caja de campo, grupos de filas, rejilla de cifras y botones— para
/// que no quede ni un control genérico de Material.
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

import '../../app/layout_resolver.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_gradients.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../domain/spotify_import.dart';
import '../../state/catalog_controller.dart';
import '../../state/import_controller.dart';
import '../../ui/artwork_image.dart';
import '../../ui/button_size.dart';
import '../../ui/error_state.dart';
import '../../ui/field_box.dart';
import '../../ui/ghost_button.dart';
import '../../ui/loading_state.dart';
import '../../ui/primary_button.dart';
import '../../ui/settings_group.dart';
import '../../ui/strings/app_strings.dart';
import '../profile/sub_page.dart';

class SpotifyImportScreen extends ConsumerStatefulWidget {
  const SpotifyImportScreen({this.initialUrl, super.key});

  /// Enlace pegado en Search (D-30): si viene, el flujo arranca solo.
  final String? initialUrl;

  @override
  ConsumerState<SpotifyImportScreen> createState() =>
      _SpotifyImportScreenState();
}

class _SpotifyImportScreenState extends ConsumerState<SpotifyImportScreen> {
  final TextEditingController _url = TextEditingController();
  String? _urlError;

  @override
  void initState() {
    super.initState();
    final String? initialUrl = widget.initialUrl;
    if (initialUrl == null) {
      return;
    }
    _url.text = initialUrl;
    // Un proveedor no se modifica mientras se construye el árbol.
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) {
        _submit(ref.read(importControllerProvider.notifier));
      }
    });
  }

  @override
  void dispose() {
    _url.dispose();
    super.dispose();
  }

  /// Nada de arrancar el flujo con una cadena cualquiera: si no es un enlace
  /// de Spotify, se dice y se queda donde está.
  void _submit(ImportController controller) {
    final String url = _url.text.trim();
    if (!isSpotifyLink(url)) {
      setState(() => _urlError = AppStrings.spotifyImportUrlInvalid);
      return;
    }
    setState(() => _urlError = null);
    controller.submitUrl(url);
  }

  @override
  Widget build(BuildContext context) {
    final SpotifyImportState state = ref.watch(importControllerProvider);
    final ImportController controller = ref.read(
      importControllerProvider.notifier,
    );
    final MeloraShell shell = ref.watch(meloraShellProvider);

    return SubPage(
      title: AppStrings.spotifyImportTitle,
      lead: state.phase == SpotifyImportPhase.idle
          ? AppStrings.spotifyImportLead
          : null,
      children: switch (state.phase) {
        SpotifyImportPhase.idle => <Widget>[
          _UrlForm(
            shell: shell,
            controller: _url,
            error: _urlError,
            onErrorCleared: () {
              if (_urlError != null) {
                setState(() => _urlError = null);
              }
            },
            onSubmit: () => _submit(controller),
          ),
        ],
        SpotifyImportPhase.fetching => const <Widget>[
          LoadingState(lineCount: 4),
        ],
        SpotifyImportPhase.preview => _preview(state, controller, shell),
        SpotifyImportPhase.importing => <Widget>[_Importing(state: state)],
        SpotifyImportPhase.done => _summary(state, shell),
        // El proveedor caído se dice, no se disimula (`D-40`).
        SpotifyImportPhase.providerUnavailable => <Widget>[
          ErrorState(
            icon: Icons.cloud_off,
            title: AppStrings.spotifyImportUnavailable,
            message: state.errorMessage,
            shell: shell,
            onRetry: controller.reset,
          ),
        ],
      },
    );
  }

  List<Widget> _preview(
    SpotifyImportState state,
    ImportController controller,
    MeloraShell shell,
  ) {
    final SpotifyImportPreview? preview = state.preview;
    if (preview == null) {
      return const <Widget>[];
    }
    return <Widget>[
      _PreviewCard(preview: preview),
      SettingsGroup(
        shell: shell,
        rows: <SettingsRow>[
          SettingsRow.toggle(
            label: AppStrings.spotifyImportDownloadMissing,
            subtitle: AppStrings.savedToServerNotYourDevice(shell),
            toggleValue: state.downloadMissingTracks,
            onToggleChanged: controller.setDownloadMissingTracks,
          ),
        ],
      ),
      Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: <Widget>[
          PrimaryButton(
            label: AppStrings.spotifyImportConfirm,
            shell: shell,
            onPressed: controller.confirmImport,
          ),
          const SizedBox(height: 10),
          GhostButton(
            label: AppStrings.cancel,
            shell: shell,
            onPressed: controller.cancel,
          ),
        ],
      ),
    ];
  }

  /// Resumen final (`D-30`): encontradas, descargadas, ya existentes,
  /// pendientes, las que necesitan selección y las fallidas. Cada número
  /// tiene un significado distinto y por eso se enseñan por separado.
  List<Widget> _summary(SpotifyImportState state, MeloraShell shell) {
    final SpotifyImportSummary? summary = state.summary;
    if (summary == null) {
      return const <Widget>[];
    }
    return <Widget>[
      if (state.preview != null) _PreviewCard(preview: state.preview!),
      SubPageStats(
        stats: <SubPageStat>[
          SubPageStat(
            label: AppStrings.spotifyImportFound,
            value: '${summary.found}',
          ),
          SubPageStat(
            label: AppStrings.spotifyImportDownloaded,
            value: '${summary.downloaded}',
            color: AppColors.success,
          ),
          SubPageStat(
            label: AppStrings.spotifyImportAlreadyPresent,
            value: '${summary.alreadyPresent}',
            color: AppColors.blueLight,
          ),
          SubPageStat(
            label: AppStrings.spotifyImportPending,
            value: '${summary.pending}',
            color: AppColors.warningLight,
          ),
          SubPageStat(
            label: AppStrings.needsPickTitle,
            value: '${summary.needsPick}',
            color: AppColors.violetLight,
          ),
          SubPageStat(
            label: AppStrings.spotifyImportFailed,
            value: '${summary.failed}',
            color: AppColors.errorLight,
          ),
        ],
      ),
      PrimaryButton(
        label: AppStrings.close,
        shell: shell,
        onPressed: () {
          ref.read(importControllerProvider.notifier).reset();
          context.pop();
        },
      ),
    ];
  }
}

class _UrlForm extends StatelessWidget {
  const _UrlForm({
    required this.shell,
    required this.controller,
    required this.onSubmit,
    required this.error,
    required this.onErrorCleared,
  });

  final MeloraShell shell;
  final TextEditingController controller;
  final VoidCallback onSubmit;

  /// Mensaje bajo el campo cuando lo pegado no es un enlace de playlist.
  final String? error;
  final VoidCallback onErrorCleared;

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        const FieldLabel(AppStrings.spotifyImportUrlLabel),
        const SizedBox(height: 9),
        FieldBox(
          controller: controller,
          hint: AppStrings.spotifyImportUrlHint,
          keyboardType: TextInputType.url,
          autofocus: true,
          hasError: error != null,
          onChanged: (_) => onErrorCleared(),
          onSubmitted: (_) => onSubmit(),
        ),
        if (error != null) ...<Widget>[
          const SizedBox(height: 7),
          Text(
            error!,
            style: AppTypography.caption.copyWith(color: AppColors.errorLight),
          ),
        ],
        const SizedBox(height: 18),
        PrimaryButton(
          label: AppStrings.spotifyImportFetch,
          size: ButtonSize.large,
          shell: shell,
          onPressed: onSubmit,
        ),
      ],
    );
  }
}

/// Portada, nombre, propietario y número de pistas de la playlist de origen.
class _PreviewCard extends ConsumerWidget {
  const _PreviewCard({required this.preview});

  final SpotifyImportPreview preview;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    return Container(
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: AppColors.surface,
        borderRadius: BorderRadius.circular(18),
        border: Border.all(color: AppColors.cardBorder),
      ),
      child: Row(
        children: <Widget>[
          ArtworkImage(
            artwork: ref
                .read(catalogControllerProvider.notifier)
                .artworkOf(preview.artworkId),
            artworkId: preview.artworkId,
            fallbackSeed: preview.sourceUrl,
            fallbackText: preview.playlistName,
            size: 72,
            radius: BorderRadius.circular(16),
          ),
          const SizedBox(width: 14),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                Text(
                  preview.playlistName,
                  style: AppTypography.sheetTitle.copyWith(fontSize: 17),
                ),
                const SizedBox(height: 4),
                if (preview.ownerName != null) ...<Widget>[
                  Text(preview.ownerName!, style: AppTypography.rowSubtitle),
                  const SizedBox(height: 2),
                ],
                Text(
                  AppStrings.playlistTrackCountLabel(preview.trackCount),
                  style: AppTypography.caption,
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

/// Resolución en curso: texto y la barra de progreso con el degradado de
/// descarga.
class _Importing extends StatelessWidget {
  const _Importing({required this.state});

  final SpotifyImportState state;

  @override
  Widget build(BuildContext context) {
    final int total = state.preview?.trackCount ?? 0;
    final double fraction = total == 0 ? 0 : state.resolvedCount / total;
    return Container(
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
        color: AppColors.surface,
        borderRadius: BorderRadius.circular(18),
        border: Border.all(color: AppColors.cardBorder),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: <Widget>[
          Text(
            AppStrings.spotifyImportResolving(state.resolvedCount, total),
            style: AppTypography.cardTitle,
          ),
          const SizedBox(height: 12),
          ClipRRect(
            borderRadius: BorderRadius.circular(4),
            child: Container(
              height: 6,
              color: AppColors.progressTrack,
              alignment: Alignment.centerLeft,
              child: FractionallySizedBox(
                alignment: Alignment.centerLeft,
                widthFactor: fraction.clamp(0.0, 1.0),
                child: DecoratedBox(
                  decoration: BoxDecoration(gradient: AppGradients.progress),
                  child: const SizedBox.expand(),
                ),
              ),
            ),
          ),
        ],
      ),
    );
  }
}
