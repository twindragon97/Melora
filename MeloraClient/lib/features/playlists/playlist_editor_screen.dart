/// Crear y editar playlist (`m0-client-architecture.md` §9.1 #15 y #16).
///
/// Estas dos pantallas **no existían en el prototipo**: `D-10` las incorpora
/// al alcance de v1 junto con renombrar, describir, reordenar y borrar. Se
/// componen con las piezas del prototipo: cabecera con "‹", cajas de campo,
/// filas con asa y "✕" como las de la cola, y el botón rojo de las subvistas.
///
/// `D-10` también fija que la portada es **automática**: un mosaico generado
/// con las carátulas de las canciones. Las portadas personalizadas quedan
/// fuera de v1, así que aquí no hay ningún control para subir una imagen.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/routing/navigate.dart';
import '../../app/routing/routes.dart';
import '../../app/theme/app_colors.dart';
import '../../app/theme/app_typography.dart';
import '../../app/theme/melora_shell.dart';
import '../../data/api/playlists_repository.dart';
import '../../state/playlists_controller.dart';
import '../../state/toast_controller.dart';
import '../../ui/button_size.dart';
import '../../ui/empty_state.dart';
import '../../ui/field_box.dart';
import '../../ui/melora_sheet.dart';
import '../../ui/primary_button.dart';
import '../../ui/strings/app_strings.dart';
import '../common/page_header.dart';
import '../common/page_layout.dart';
import '../profile/sub_page.dart';

/// Crear una playlist nueva.
class PlaylistCreateScreen extends ConsumerStatefulWidget {
  const PlaylistCreateScreen({super.key});

  @override
  ConsumerState<PlaylistCreateScreen> createState() =>
      _PlaylistCreateScreenState();
}

class _PlaylistCreateScreenState extends ConsumerState<PlaylistCreateScreen> {
  final TextEditingController _name = TextEditingController();
  final TextEditingController _description = TextEditingController();
  String? _nameError;

  @override
  void dispose() {
    _name.dispose();
    _description.dispose();
    super.dispose();
  }

  Future<void> _create() async {
    if (_name.text.trim().isEmpty) {
      setState(() => _nameError = AppStrings.playlistNameRequired);
      return;
    }
    final PlaylistsResult<PlaylistSummary> result = await ref
        .read(playlistsControllerProvider.notifier)
        .create(
          name: _name.text.trim(),
          description: _description.text.trim().isEmpty
              ? null
              : _description.text.trim(),
        );
    if (!mounted || result is! PlaylistsSuccess<PlaylistSummary>) {
      return;
    }
    ref.read(toastControllerProvider.notifier).show(AppStrings.playlistCreated);
    replaceCurrentScreen(context, ref, Routes.playlist(result.value.id));
  }

  @override
  Widget build(BuildContext context) {
    return SubPage(
      title: AppStrings.createPlaylist,
      largeTitle: true,
      children: <Widget>[
        _PlaylistFields(
          name: _name,
          description: _description,
          nameError: _nameError,
          autofocus: true,
          onNameChanged: () {
            if (_nameError != null) {
              setState(() => _nameError = null);
            }
          },
        ),
        PrimaryButton(
          label: AppStrings.createPlaylist,
          size: ButtonSize.large,
          shell: MeloraShell.mobile,
          onPressed: _create,
        ),
      ],
    );
  }
}

/// Nombre y descripción con las cajas de campo del prototipo.
class _PlaylistFields extends StatelessWidget {
  const _PlaylistFields({
    required this.name,
    required this.description,
    this.nameError,
    this.autofocus = false,
    this.onNameChanged,
  });

  final TextEditingController name;
  final TextEditingController description;
  final String? nameError;
  final bool autofocus;
  final VoidCallback? onNameChanged;

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: <Widget>[
        const FieldLabel(AppStrings.playlistNameLabel),
        const SizedBox(height: 9),
        FieldBox(
          controller: name,
          autofocus: autofocus,
          hasError: nameError != null,
          onChanged: (_) => onNameChanged?.call(),
        ),
        if (nameError != null) ...<Widget>[
          const SizedBox(height: 7),
          Text(
            nameError!,
            style: AppTypography.caption.copyWith(color: AppColors.errorLight),
          ),
        ],
        const SizedBox(height: 16),
        const FieldLabel(AppStrings.playlistDescriptionLabel),
        const SizedBox(height: 9),
        FieldBox(controller: description),
      ],
    );
  }
}

/// Editar una playlist existente: nombre, descripción, orden, contenido y
/// borrado.
class PlaylistEditScreen extends ConsumerStatefulWidget {
  const PlaylistEditScreen({required this.playlistId, super.key});

  final String playlistId;

  @override
  ConsumerState<PlaylistEditScreen> createState() => _PlaylistEditScreenState();
}

class _PlaylistEditScreenState extends ConsumerState<PlaylistEditScreen> {
  late final TextEditingController _name;
  late final TextEditingController _description;
  bool _initialised = false;

  @override
  void dispose() {
    if (_initialised) {
      _name.dispose();
      _description.dispose();
    }
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final PlaylistsController controller = ref.read(
      playlistsControllerProvider.notifier,
    );
    ref.watch(playlistsControllerProvider);
    final PlaylistSummary? playlist = controller.summaryOf(widget.playlistId);

    if (playlist == null) {
      return const SubPage(
        title: AppStrings.playlistEdit,
        largeTitle: true,
        children: <Widget>[
          EmptyState(
            icon: Icons.queue_music_outlined,
            title: AppStrings.playlistNotFound,
            shell: MeloraShell.mobile,
          ),
        ],
      );
    }

    if (!_initialised) {
      _name = TextEditingController(text: playlist.name);
      _description = TextEditingController(text: playlist.description ?? '');
      _initialised = true;
    }

    return Scaffold(
      backgroundColor: AppColors.app,
      body: SafeArea(
        bottom: false,
        child: CustomScrollView(
          slivers: <Widget>[
            SliverPadding(
              padding: const EdgeInsets.fromLTRB(
                pageSideGap,
                pageTopGap,
                pageSideGap,
                0,
              ),
              sliver: SliverList.list(
                children: <Widget>[
                  PageHeader(
                    title: AppStrings.playlistEdit,
                    trailing: _SavePill(
                      onTap: () async {
                        final String description = _description.text.trim();
                        final PlaylistsErrorCode? failure = await controller
                            .update(
                              playlist.id,
                              name: _name.text.trim(),
                              description: (
                                value: description.isEmpty ? null : description,
                              ),
                            );
                        if (!context.mounted || failure != null) {
                          return;
                        }
                        ref
                            .read(toastControllerProvider.notifier)
                            .show(AppStrings.playlistSaved);
                        context.pop();
                      },
                    ),
                  ),
                  const SizedBox(height: 20),
                  _PlaylistFields(name: _name, description: _description),
                  const SizedBox(height: 22),
                  Text(
                    AppStrings.playlistReorderHint.toUpperCase(),
                    style: AppTypography.overline.copyWith(
                      color: AppColors.textFaint,
                    ),
                  ),
                  const SizedBox(height: 8),
                ],
              ),
            ),
            SliverPadding(
              padding: const EdgeInsets.fromLTRB(
                pageSideGap,
                22,
                pageSideGap,
                pageBottomGap,
              ),
              sliver: SliverToBoxAdapter(
                child: SubPageAction(
                  label: AppStrings.playlistDelete,
                  style: SubPageActionStyle.destructiveSoft,
                  onPressed: () =>
                      _confirmDelete(context, controller, playlist),
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }

  /// Borrar es destructivo, así que **siempre** pasa por confirmación.
  void _confirmDelete(
    BuildContext context,
    PlaylistsController controller,
    PlaylistSummary playlist,
  ) {
    showMeloraSheet<void>(
      context: context,
      title: AppStrings.playlistDeleteConfirmTitle,
      subtitle: AppStrings.playlistDeleteConfirmBody(playlist.name),
      children: <Widget>[
        SheetRow(
          title: AppStrings.playlistDelete,
          destructive: true,
          onTap: () {
            closeMeloraSheet(context);
            unawaited(controller.delete(playlist.id));
            ref
                .read(toastControllerProvider.notifier)
                .show(AppStrings.playlistDeleted);
            replaceCurrentScreen(context, ref, Routes.libraryPlaylists);
          },
        ),
      ],
    );
  }
}

/// Píldora "Save" de la cabecera, con el degradado de acción.
class _SavePill extends StatelessWidget {
  const _SavePill({required this.onTap});

  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return PrimaryButton(
      label: AppStrings.save,
      size: ButtonSize.small,
      shell: MeloraShell.mobile,
      onPressed: onTap,
    );
  }
}
