/// Importación de una playlist de Spotify (`m20-spotify-import.md` §4.2).
///
/// No hay prototipo de esta pantalla: se monta con piezas que ya existen
/// (`SubPage`, `PlaylistCover`, `StatusBanner`, `SettingsGroup`,
/// `ProgressStrip`, `SubPageStats`, `MeloraSheet`) para que no quede ni un
/// control genérico de Material. En escritorio `SubPage` monta la columna
/// central de `DesktopColumnPage`, no la página móvil.
///
/// `D-30`: URL → vista previa → confirmar → progreso → resumen.
/// `D-31`: lo importado es una copia, no una sincronización.
/// `D-40`: si el proveedor falla se dice, con un aviso que se queda.
///
/// Feedback (`ui-feedback-guide.md` §3): Import pasa a «Starting…» al
/// instante (R1); la espera de Spotify está rotulada y no parece una pausa
/// (R6, R7); un fallo deja `StatusBanner` persistente (R4); el cambio de fase
/// se anuncia (R10); las animaciones se paran con movimiento reducido (R11).
library;

import 'package:flutter/material.dart';
import 'package:flutter/semantics.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/layout_resolver.dart';
import '../../app/routing/routes.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../data/api/catalog_responses.dart' show TrackListItemResponse;
import '../../data/api/library_saves_repository.dart'
    show LibrarySavesErrorCode;
import '../../data/api/spotify_imports_repository.dart' as api;
import '../../domain/playback_context.dart';
import '../../domain/spotify_import.dart';
import '../../domain/track_list.dart';
import '../../state/import_controller.dart';
import '../../state/needs_pick_controller.dart';
import '../../state/playback_controller.dart';
import '../../state/server_catalog_controller.dart'
    show trackListItemFromResponse;
import '../../ui/button_size.dart';
import '../../ui/field_box.dart';
import '../../ui/ghost_button.dart';
import '../../ui/melora_sheet.dart';
import '../../ui/playlist_cover.dart';
import '../../ui/primary_button.dart';
import '../../ui/progress_strip.dart';
import '../../ui/search_entity_rows.dart';
import '../../ui/settings_group.dart';
import '../../ui/strings/app_strings.dart';
import '../../ui/track_row.dart';
import '../detail/detail_scaffold.dart'
    show handleTrackAction, showTrackActionSheet;
import '../downloads/download_row_overlay.dart' show watchRowDownloadOverlay;
import '../downloads/needs_pick_screen.dart'
    show showNeedsPickSheetForResolution;
import '../onboarding/onboarding_widgets.dart';
import '../profile/sub_page.dart';
import 'import_messages.dart';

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
  late final ImportController _controller;
  String? _urlError;

  @override
  void initState() {
    super.initState();
    _controller = ref.read(importControllerProvider.notifier);
    final String? initialUrl = widget.initialUrl;
    if (initialUrl != null) {
      _url.text = initialUrl;
    }
    // Un proveedor no se modifica mientras se construye el árbol.
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) {
        return;
      }
      if (initialUrl != null) {
        _submit();
      } else if (ref.read(importControllerProvider).phase !=
          SpotifyImportPhase.idle) {
        // Un flujo de una visita anterior no debe asomar en un formulario nuevo.
        _controller.reset();
      }
    });
  }

  @override
  void dispose() {
    // Atrás o cierre: el sondeo se para, la importación sigue en el servidor.
    _controller.stopWatching();
    _url.dispose();
    super.dispose();
  }

  /// Nada de arrancar el flujo con una cadena cualquiera: si no es un enlace
  /// de Spotify, se dice y se queda donde está.
  void _submit() {
    final String url = _url.text.trim();
    if (!isSpotifyLink(url)) {
      setState(() => _urlError = AppStrings.spotifyImportUrlInvalid);
      return;
    }
    setState(() => _urlError = null);
    _controller.start(url);
  }

  void _close() {
    if (context.canPop()) {
      context.pop();
    } else {
      context.go(Routes.library);
    }
  }

  void _openPlaylist(String playlistId) {
    context.pushReplacement(Routes.playlist(playlistId));
  }

  /// El álbum quedó guardado: se sustituye esta pantalla por su página única
  /// (ADR-0031); el aviso «Saved to your library» ya lo puso el controlador.
  void _openSavedAlbum() {
    final String? albumRef = ref.read(importControllerProvider).albumRef;
    if (albumRef == null) {
      return;
    }
    _controller.reset();
    context.pushReplacement(Routes.albumPage(albumRef));
  }

  void _continueInBackground() {
    _controller.continueInBackground();
    _close();
  }

  Future<void> _onImport() async {
    if (ref.read(importControllerProvider).alreadyImported.isNotEmpty) {
      await _askAlreadyImported();
      return;
    }
    await _controller.confirm();
    if (!mounted) {
      return;
    }
    // Carrera entre la vista previa y crear (§1.3): el servidor avisa.
    if (ref.read(importControllerProvider).errorCode ==
        api.SpotifyImportErrorCode.alreadyImported) {
      await _askAlreadyImported();
    }
  }

  /// D-282.3: abrir la que ya existe o importar otra vez como copia.
  Future<void> _askAlreadyImported() {
    final List<api.AlreadyImportedPlaylist> copies = ref
        .read(importControllerProvider)
        .alreadyImported;
    return showMeloraSheet<void>(
      context: context,
      title: AppStrings.spotifyImportAlreadySheetTitle,
      subtitle: AppStrings.spotifyImportAlreadySheetSubtitle,
      children: <Widget>[
        for (final api.AlreadyImportedPlaylist copy in copies)
          SheetRow(
            title: AppStrings.spotifyImportOpenIt,
            subtitle: copy.name,
            onTap: () {
              closeMeloraSheet(context);
              _openPlaylist(copy.playlistId);
            },
          ),
        SheetRow(
          title: AppStrings.spotifyImportAnotherCopy,
          onTap: () {
            closeMeloraSheet(context);
            _controller.confirm(allowDuplicate: true);
          },
        ),
      ],
    );
  }

  @override
  Widget build(BuildContext context) {
    final SpotifyImportState state = ref.watch(importControllerProvider);
    final MeloraShell shell = ref.watch(meloraShellProvider);

    ref.listen<SpotifyImportPhase>(
      importControllerProvider.select((SpotifyImportState s) => s.phase),
      (SpotifyImportPhase? previous, SpotifyImportPhase next) {
        final String? announcement = _announcementFor(next);
        if (announcement != null) {
          SemanticsService.sendAnnouncement(
            View.of(context),
            announcement,
            Directionality.of(context),
          );
        }
        if (next == SpotifyImportPhase.albumSaved) {
          _openSavedAlbum();
        }
        if (next == SpotifyImportPhase.pickTrack) {
          _openVersionSheet();
        }
      },
    );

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
            onSubmit: _submit,
          ),
        ],
        SpotifyImportPhase.fetching => const <Widget>[
          _WaitingBlock(label: AppStrings.spotifyImportReading),
        ],
        SpotifyImportPhase.preview ||
        SpotifyImportPhase.starting => _preview(state, shell),
        SpotifyImportPhase.importing => _importing(state, shell),
        SpotifyImportPhase.done => _done(state, shell),
        SpotifyImportPhase.failed => _failed(state, shell),
        SpotifyImportPhase.findingTrack => const <Widget>[
          _WaitingBlock(label: AppStrings.spotifyImportFindingTrack),
        ],
        SpotifyImportPhase.trackFound => _trackFound(state, shell),
        SpotifyImportPhase.pickTrack => _pickTrack(shell),
        SpotifyImportPhase.findingAlbum => const <Widget>[
          _WaitingBlock(label: AppStrings.spotifyImportFindingAlbum),
        ],
        SpotifyImportPhase.chooseAlbum => _chooseAlbum(state, shell),
        SpotifyImportPhase.albumSaved => const <Widget>[
          _WaitingBlock(label: AppStrings.spotifyImportAlbumSaved),
        ],
      },
    );
  }

  String? _announcementFor(SpotifyImportPhase phase) => switch (phase) {
    SpotifyImportPhase.importing => AppStrings.spotifyImportReading,
    SpotifyImportPhase.findingAlbum => AppStrings.spotifyImportFindingAlbum,
    SpotifyImportPhase.findingTrack => AppStrings.spotifyImportFindingTrack,
    SpotifyImportPhase.trackFound => AppStrings.spotifyImportTrackFoundTitle,
    SpotifyImportPhase.pickTrack => AppStrings.spotifyImportPickTrackTitle,
    SpotifyImportPhase.chooseAlbum => AppStrings.spotifyImportChooseAlbumTitle,
    SpotifyImportPhase.albumSaved => AppStrings.spotifyImportAlbumSaved,
    SpotifyImportPhase.done => AppStrings.spotifyImportDone,
    SpotifyImportPhase.failed => AppStrings.spotifyImportErrorTitle,
    _ => null,
  };

  List<Widget> _preview(SpotifyImportState state, MeloraShell shell) {
    final api.SpotifyImportPreview? preview = state.preview;
    if (preview == null) {
      return const <Widget>[];
    }
    final bool isStarting = state.phase == SpotifyImportPhase.starting;
    final api.SpotifyImportErrorCode? errorCode = state.errorCode;
    return <Widget>[
      _ImportHeader(
        name: preview.name,
        ownerName: preview.ownerName,
        trackCount: preview.total,
      ),
      if (preview.isPersonalizedMix)
        const StatusBanner(
          color: AppColors.warningLight,
          title: AppStrings.spotifyImportMixTitle,
          message: AppStrings.spotifyImportMixMessage,
        ),
      if (preview.nameTruncated || preview.descriptionTruncated)
        const StatusBanner(
          color: AppColors.blueLight,
          title: AppStrings.spotifyImportTruncatedTitle,
          message: AppStrings.spotifyImportTruncatedMessage,
        ),
      if (preview.skippedLocal > 0 || preview.skippedEpisode > 0)
        StatusBanner(
          color: AppColors.blueLight,
          title: AppStrings.spotifyImportSkippedTitle,
          message:
              '${AppStrings.spotifyImportSkippedMessage} '
              '${AppStrings.spotifyImportSkippedCounts(preview.skippedLocal, preview.skippedEpisode)}',
        ),
      if (state.alreadyImported.isNotEmpty)
        const StatusBanner(
          color: AppColors.violetLight,
          title: AppStrings.spotifyImportAlreadyTitle,
          message: AppStrings.spotifyImportAlreadyMessage,
        ),
      if (preview.sample.isNotEmpty)
        SettingsGroup(
          shell: shell,
          rows: <SettingsRow>[
            for (final api.SpotifySampleTrack track in preview.sample)
              SettingsRow.label(
                label: track.title,
                subtitle: track.artists.join(', '),
              ),
          ],
        ),
      SettingsGroup(
        shell: shell,
        rows: <SettingsRow>[
          SettingsRow.toggle(
            label: AppStrings.spotifyImportDownloadMissing,
            subtitle: AppStrings.savedToServerNotYourDevice(shell),
            toggleValue: state.download,
            disabledReason: preview.canDownload
                ? null
                : AppStrings.spotifyImportDownloadForbidden,
            onToggleChanged: preview.canDownload && !isStarting
                ? _controller.setDownload
                : null,
          ),
        ],
      ),
      // R4: el fallo del `POST` se queda a la vista, junto al botón.
      if (errorCode != null &&
          errorCode != api.SpotifyImportErrorCode.alreadyImported)
        StatusBanner(
          color: AppColors.errorLight,
          title: AppStrings.spotifyImportErrorTitle,
          message: importRequestErrorMessage(errorCode),
        ),
      Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: <Widget>[
          PrimaryButton(
            label: isStarting
                ? AppStrings.spotifyImportStarting
                : AppStrings.spotifyImportConfirm,
            shell: shell,
            onPressed: isStarting ? null : _onImport,
          ),
          const SizedBox(height: 10),
          GhostButton(
            label: AppStrings.cancel,
            shell: shell,
            onPressed: isStarting ? null : _controller.cancel,
          ),
        ],
      ),
    ];
  }

  List<Widget> _importing(SpotifyImportState state, MeloraShell shell) {
    final api.SpotifyImport? job = state.job;
    final api.SpotifyImportCounts counts =
        job?.counts ?? const api.SpotifyImportCounts();
    final int? total = counts.total;
    final bool isResolving = job?.state == api.SpotifyImportState.resolving;
    final int resolved = counts.matched + counts.needsPick + counts.notFound;
    return <Widget>[
      _ImportHeader(
        name: job?.name ?? state.preview?.name ?? '',
        ownerName: state.preview?.ownerName,
        trackCount: total ?? state.preview?.total,
      ),
      if (job?.isPersonalizedMix ?? false)
        const StatusBanner(
          color: AppColors.warningLight,
          title: AppStrings.spotifyImportMixTitle,
          message: AppStrings.spotifyImportMixMessage,
        ),
      _ProgressCard(
        label: isResolving && total != null
            ? AppStrings.spotifyImportFindingSongs(resolved, total)
            : AppStrings.spotifyImportReading,
        fraction: isResolving && total != null && total > 0
            ? resolved / total
            : null,
      ),
      if (isResolving) _CountsGrid(counts: counts, includeAll: false),
      if (state.isConnectionLost)
        const StatusBanner(
          color: AppColors.warningLight,
          title: AppStrings.spotifyImportConnectionLost,
        ),
      Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: <Widget>[
          if (state.isConnectionLost) ...<Widget>[
            PrimaryButton(
              label: AppStrings.spotifyImportCheckAgain,
              shell: shell,
              onPressed: _controller.refresh,
            ),
            const SizedBox(height: 10),
          ],
          GhostButton(
            label: AppStrings.spotifyImportContinueInBackground,
            shell: shell,
            onPressed: _continueInBackground,
          ),
          const SizedBox(height: 8),
          const Text(
            AppStrings.spotifyImportBackgroundHint,
            style: AppTypography.caption,
            textAlign: TextAlign.center,
          ),
        ],
      ),
    ];
  }

  List<Widget> _done(SpotifyImportState state, MeloraShell shell) {
    final api.SpotifyImport? job = state.job;
    if (job == null) {
      return const <Widget>[];
    }
    final String? playlistId = job.playlistId;
    return <Widget>[
      _ImportHeader(
        name: job.name ?? state.preview?.name ?? '',
        ownerName: state.preview?.ownerName,
        trackCount: job.counts.total,
      ),
      const StatusBanner(
        color: AppColors.success,
        title: AppStrings.spotifyImportDone,
      ),
      _CountsGrid(counts: job.counts, includeAll: true),
      if (playlistId != null)
        Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: <Widget>[
            PrimaryButton(
              label: AppStrings.spotifyImportOpenPlaylist,
              shell: shell,
              onPressed: () => _openPlaylist(playlistId),
            ),
            if (job.counts.needsPick > 0) ...<Widget>[
              const SizedBox(height: 10),
              GhostButton(
                label: AppStrings.spotifyImportReviewPicks(
                  job.counts.needsPick,
                ),
                shell: shell,
                onPressed: () => _openPlaylist(playlistId),
              ),
            ],
          ],
        ),
    ];
  }

  List<Widget> _failed(SpotifyImportState state, MeloraShell shell) {
    final api.SpotifyImportFailure? failure = state.failure;
    final String message = failure != null
        ? importFailureMessage(failure)
        : importRequestErrorMessage(
            state.errorCode ?? api.SpotifyImportErrorCode.unexpected,
          );
    return <Widget>[
      StatusBanner(
        color: AppColors.errorLight,
        title: AppStrings.spotifyImportErrorTitle,
        message: message,
      ),
      Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: <Widget>[
          PrimaryButton(
            label: AppStrings.spotifyImportTryAgain,
            shell: shell,
            onPressed: _controller.retry,
          ),
          const SizedBox(height: 10),
          GhostButton(
            label: AppStrings.close,
            shell: shell,
            onPressed: () {
              _controller.reset();
              _close();
            },
          ),
        ],
      ),
    ];
  }

  /// Canción encontrada (§4.5): la pantalla no tiene página de pista, así que
  /// la fila se enseña aquí con sus acciones de siempre. Nada se descargó.
  List<Widget> _trackFound(SpotifyImportState state, MeloraShell shell) {
    final TrackListItemResponse? row = state.trackRow;
    if (row == null) {
      return const <Widget>[];
    }
    return <Widget>[
      const StatusBanner(
        color: AppColors.success,
        title: AppStrings.spotifyImportTrackFoundTitle,
        message: AppStrings.spotifyImportTrackFoundMessage,
      ),
      Container(
        decoration: BoxDecoration(
          color: AppColors.surface,
          borderRadius: BorderRadius.circular(18),
          border: Border.all(color: AppColors.cardBorder),
        ),
        child: _FoundTrackRow(item: trackListItemFromResponse(row)),
      ),
      GhostButton(
        label: AppStrings.close,
        shell: shell,
        onPressed: () {
          _controller.reset();
          _close();
        },
      ),
    ];
  }

  /// La hoja de versiones existente. Al cerrarse, si el usuario eligió, el
  /// mismo enlace se abre ya resuelto; si la descartó, la pantalla se queda
  /// con el botón para volver a abrirla.
  void _openVersionSheet() {
    WidgetsBinding.instance.addPostFrameCallback((_) async {
      final String? resolutionId = ref
          .read(importControllerProvider)
          .pickResolutionId;
      if (!mounted || resolutionId == null) {
        return;
      }
      await showNeedsPickSheetForResolution(
        context,
        ref,
        resolutionId: resolutionId,
        trackId: null,
        variantKey: null,
        requestDownloadOnChoice: false,
      );
      if (!mounted) {
        return;
      }
      final NeedsPickState pick = ref.read(needsPickControllerProvider);
      if (pick.status == NeedsPickStatus.settled &&
          (pick.serverState == null ||
              pick.serverState == 'resolved_auto' ||
              pick.serverState == 'resolved_manual')) {
        await _controller.openAfterPick();
      }
    });
  }

  List<Widget> _pickTrack(MeloraShell shell) {
    return <Widget>[
      const StatusBanner(
        color: AppColors.violetLight,
        title: AppStrings.spotifyImportPickTrackTitle,
        message: AppStrings.spotifyImportPickTrackMessage,
      ),
      Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: <Widget>[
          PrimaryButton(
            label: AppStrings.spotifyImportChooseVersion,
            shell: shell,
            onPressed: _openVersionSheet,
          ),
          const SizedBox(height: 10),
          GhostButton(
            label: AppStrings.cancel,
            shell: shell,
            onPressed: _controller.cancel,
          ),
        ],
      ),
    ];
  }

  /// Candidatas como filas de álbum de búsqueda (§4.5). Mientras una se
  /// guarda, su fila dice «Saving…» y las demás no responden (R1, R6).
  List<Widget> _chooseAlbum(SpotifyImportState state, MeloraShell shell) {
    final bool isSaving = state.savingBrowseId != null;
    final LibrarySavesErrorCode? saveError = state.albumSaveError;
    return <Widget>[
      const StatusBanner(
        color: AppColors.violetLight,
        title: AppStrings.spotifyImportChooseAlbumTitle,
        message: AppStrings.spotifyImportChooseAlbumMessage,
      ),
      Container(
        decoration: BoxDecoration(
          color: AppColors.surface,
          borderRadius: BorderRadius.circular(18),
          border: Border.all(color: AppColors.cardBorder),
        ),
        child: Column(
          children: <Widget>[
            for (final api.SpotifyAlbumCandidate candidate
                in state.albumCandidates)
              SearchAlbumRow(
                title: candidate.title,
                subtitle: state.savingBrowseId == candidate.browseId
                    ? AppStrings.spotifyImportSavingAlbum
                    : <String>[
                        ...candidate.artists,
                        if (candidate.year != null) '${candidate.year}',
                        if (candidate.trackCount != null)
                          AppStrings.playlistTrackCountLabel(
                            candidate.trackCount!,
                          ),
                      ].join(' · '),
                artworkId: candidate.artwork?.artworkId,
                shell: shell,
                onTap: isSaving
                    ? null
                    : () => _controller.chooseAlbum(candidate),
              ),
          ],
        ),
      ),
      if (saveError != null)
        StatusBanner(
          color: AppColors.errorLight,
          title: AppStrings.spotifyImportErrorTitle,
          message: albumSaveErrorMessage(saveError),
        ),
      GhostButton(
        label: AppStrings.cancel,
        shell: shell,
        onPressed: isSaving ? null : _controller.cancel,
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

  /// Mensaje bajo el campo cuando lo pegado no es un enlace de Spotify.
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

/// Portada (caso 0 de M28: degradado con iniciales, nunca la de Spotify, D-283.4
/// y [DM-5]), nombre, propietario y número de canciones.
class _ImportHeader extends StatelessWidget {
  const _ImportHeader({
    required this.name,
    required this.ownerName,
    required this.trackCount,
  });

  final String name;
  final String? ownerName;
  final int? trackCount;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: AppColors.surface,
        borderRadius: BorderRadius.circular(18),
        border: Border.all(color: AppColors.cardBorder),
      ),
      child: Row(
        children: <Widget>[
          PlaylistCover(
            tiles: const <String>[],
            fallbackLabel: name,
            size: 72,
            radius: BorderRadius.circular(16),
            decorative: true,
          ),
          const SizedBox(width: 14),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: <Widget>[
                Text(
                  name,
                  style: AppTypography.sheetTitle.copyWith(fontSize: 17),
                ),
                const SizedBox(height: 4),
                if (ownerName != null) ...<Widget>[
                  Text(
                    '${AppStrings.spotifyImportByOwner} $ownerName',
                    style: AppTypography.rowSubtitle,
                  ),
                  const SizedBox(height: 2),
                ],
                if (trackCount != null)
                  Text(
                    AppStrings.playlistTrackCountLabel(trackCount!),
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

/// Espera sin cifras: texto concreto y barra en movimiento (R6, R7).
class _WaitingBlock extends StatelessWidget {
  const _WaitingBlock({required this.label});

  final String label;

  @override
  Widget build(BuildContext context) {
    return _ProgressCard(label: label, fraction: null);
  }
}

/// Texto + barra. Sin [fraction] es indeterminada (aún no se conoce el
/// total); con ella, determinada y con la misma forma (R6).
class _ProgressCard extends StatelessWidget {
  const _ProgressCard({required this.label, required this.fraction});

  final String label;
  final double? fraction;

  @override
  Widget build(BuildContext context) {
    return Semantics(
      container: true,
      liveRegion: true,
      label: label,
      child: Container(
        padding: const EdgeInsets.all(16),
        decoration: BoxDecoration(
          color: AppColors.surface,
          borderRadius: BorderRadius.circular(18),
          border: Border.all(color: AppColors.cardBorder),
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: <Widget>[
            ExcludeSemantics(
              child: Text(label, style: AppTypography.cardTitle),
            ),
            const SizedBox(height: 12),
            if (fraction == null)
              const IndeterminateProgressStrip()
            else
              ProgressStrip(fraction: fraction!, height: 6),
          ],
        ),
      ),
    );
  }
}

/// Las cifras de D-30. Cada número significa algo distinto y se enseñan por
/// separado, con su texto y no sólo con el color (R10).
class _CountsGrid extends StatelessWidget {
  const _CountsGrid({required this.counts, required this.includeAll});

  final api.SpotifyImportCounts counts;

  /// Durante el progreso sólo las tres que importan (encontradas, por elegir
  /// y sin encontrar); al terminar, todas.
  final bool includeAll;

  @override
  Widget build(BuildContext context) {
    return SubPageStats(
      stats: <SubPageStat>[
        SubPageStat(
          label: AppStrings.spotifyImportFound,
          value: '${counts.matched}',
        ),
        if (includeAll) ...<SubPageStat>[
          SubPageStat(
            label: AppStrings.spotifyImportDownloaded,
            value: '${counts.downloaded}',
            color: AppColors.success,
          ),
          SubPageStat(
            label: AppStrings.spotifyImportAlreadyPresent,
            value: '${counts.alreadyOnServer}',
            color: AppColors.blueLight,
          ),
          SubPageStat(
            label: AppStrings.spotifyImportPending,
            value: '${counts.pending}',
            color: AppColors.warningLight,
          ),
        ],
        SubPageStat(
          label: AppStrings.spotifyImportNeedsPick,
          value: '${counts.needsPick}',
          color: AppColors.violetLight,
        ),
        SubPageStat(
          label: AppStrings.spotifyImportNotFound,
          value: '${counts.notFound}',
          color: AppColors.errorLight,
        ),
        if (includeAll)
          SubPageStat(
            label: AppStrings.spotifyImportFailed,
            value: '${counts.downloadFailed}',
            color: AppColors.errorLight,
          ),
      ],
    );
  }
}

/// Fila de la canción abierta desde un enlace: la misma `TrackRow` que Search,
/// sin grabar ninguna búsqueda. Tocarla reproduce (o pide confirmar la
/// descarga si no está, D-09); abrir no descarga nada por sí solo.
class _FoundTrackRow extends ConsumerWidget {
  const _FoundTrackRow({required this.item});

  final TrackListItem item;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final TrackListItem overlaid = watchRowDownloadOverlay(ref, item);
    final PlaybackSessionState playback = ref.watch(playbackControllerProvider);
    return TrackRow(
      item: overlaid,
      isNowPlaying: overlaid.track.id == playback.currentTrackId,
      isPlaying: playback.isPlayingTrackId(overlaid.track.id),
      subtitle: overlaid.track.artistAndAlbumLabel,
      onTap: () => handleTrackAction(
        context,
        ref,
        overlaid,
        TrackAction.play,
        playbackContext: const PlaybackContext.search(),
      ),
      onAction: (TrackAction action) => handleTrackAction(
        context,
        ref,
        overlaid,
        action,
        playbackContext: const PlaybackContext.search(),
      ),
      onLongPress: () => showTrackActionSheet(
        context,
        ref,
        overlaid,
        playbackContext: const PlaybackContext.search(),
      ),
    );
  }
}
