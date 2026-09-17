/// Crear y editar playlist (`m0-client-architecture.md` §9.1 #15 y #16,
/// bloque B7b).
///
/// Estas dos pantallas **no existían en el prototipo**: `D-10` las incorpora
/// al alcance de v1 junto con renombrar, describir, reordenar y borrar.
///
/// `D-10` también fija que la portada es **automática**: un mosaico generado
/// con las carátulas de las canciones. Las portadas personalizadas quedan
/// fuera de v1, así que aquí no hay ningún control para subir una imagen.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../app/routing/routes.dart';
import '../../app/theme/app_spacing.dart';
import '../../app/theme/melora_shell.dart';
import '../../domain/playlist.dart';
import '../../state/catalog_controller.dart';
import '../../state/library_controller.dart';
import '../../state/toast_controller.dart';
import '../../ui/destructive_button.dart';
import '../../ui/empty_state.dart';
import '../../ui/melora_text_field.dart';
import '../../ui/primary_button.dart';
import '../../ui/section_header.dart';
import '../../ui/strings/app_strings.dart';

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

  void _create() {
    if (_name.text.trim().isEmpty) {
      setState(() => _nameError = AppStrings.playlistNameRequired);
      return;
    }
    final Playlist created = ref
        .read(libraryControllerProvider.notifier)
        .createPlaylist(
          name: _name.text.trim(),
          description: _description.text.trim(),
        );
    ref.read(toastControllerProvider.notifier).show(AppStrings.playlistCreated);
    context.go(Routes.playlist(created.id));
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text(AppStrings.createPlaylist)),
      body: SafeArea(
        child: ListView(
          padding: const EdgeInsets.all(AppSpacing.lg),
          children: <Widget>[
            MeloraTextField(
              label: AppStrings.playlistNameLabel,
              controller: _name,
              errorText: _nameError,
              autofocus: true,
              onChanged: (_) {
                if (_nameError != null) {
                  setState(() => _nameError = null);
                }
              },
            ),
            const SizedBox(height: AppSpacing.lg),
            MeloraTextField(
              label: AppStrings.playlistDescriptionLabel,
              controller: _description,
            ),
            const SizedBox(height: AppSpacing.xl),
            PrimaryButton(
              label: AppStrings.createPlaylist,
              shell: MeloraShell.mobile,
              onPressed: _create,
            ),
          ],
        ),
      ),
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
    final LibraryController library = ref.watch(
      libraryControllerProvider.notifier,
    );
    ref.watch(libraryControllerProvider);
    final Playlist? playlist = library.playlistById(widget.playlistId);

    if (playlist == null) {
      return Scaffold(
        appBar: AppBar(title: const Text(AppStrings.playlistEdit)),
        body: const SafeArea(
          child: Center(
            child: EmptyState(
              icon: Icons.queue_music_outlined,
              title: AppStrings.playlistNotFound,
              shell: MeloraShell.mobile,
            ),
          ),
        ),
      );
    }

    if (!_initialised) {
      _name = TextEditingController(text: playlist.name);
      _description = TextEditingController(text: playlist.description);
      _initialised = true;
    }

    final CatalogController catalog = ref.read(
      catalogControllerProvider.notifier,
    );

    return Scaffold(
      appBar: AppBar(
        title: const Text(AppStrings.playlistEdit),
        actions: <Widget>[
          TextButton(
            onPressed: () {
              library
                ..renamePlaylist(playlist.id, _name.text.trim())
                ..updateDescription(playlist.id, _description.text.trim());
              ref
                  .read(toastControllerProvider.notifier)
                  .show(AppStrings.playlistSaved);
              context.pop();
            },
            child: const Text(AppStrings.save),
          ),
        ],
      ),
      body: SafeArea(
        child: Column(
          children: <Widget>[
            Padding(
              padding: const EdgeInsets.all(AppSpacing.lg),
              child: Column(
                children: <Widget>[
                  MeloraTextField(
                    label: AppStrings.playlistNameLabel,
                    controller: _name,
                  ),
                  const SizedBox(height: AppSpacing.lg),
                  MeloraTextField(
                    label: AppStrings.playlistDescriptionLabel,
                    controller: _description,
                  ),
                ],
              ),
            ),
            const Padding(
              padding: EdgeInsets.symmetric(horizontal: AppSpacing.lg),
              child: SectionHeader(title: AppStrings.playlistReorderHint),
            ),
            Expanded(
              child: ReorderableListView.builder(
                padding: const EdgeInsets.symmetric(horizontal: AppSpacing.lg),
                itemCount: playlist.trackIds.length,
                onReorder: (int oldIndex, int newIndex) => library
                    .reorderPlaylistTracks(playlist.id, oldIndex, newIndex),
                itemBuilder: (BuildContext context, int index) {
                  final String trackId = playlist.trackIds[index];
                  return ListTile(
                    key: ValueKey<String>(trackId),
                    contentPadding: EdgeInsets.zero,
                    title: Text(catalog.trackById(trackId)?.title ?? trackId),
                    subtitle: Text(
                      catalog.trackById(trackId)?.artistName ?? '',
                    ),
                    trailing: IconButton(
                      icon: const Icon(Icons.remove_circle_outline),
                      onPressed: () =>
                          library.removeTrackFromPlaylist(playlist.id, trackId),
                    ),
                  );
                },
              ),
            ),
            Padding(
              padding: const EdgeInsets.all(AppSpacing.lg),
              child: DestructiveButton(
                label: AppStrings.playlistDelete,
                shell: MeloraShell.mobile,
                onPressed: () => _confirmDelete(context, library, playlist),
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
    LibraryController library,
    Playlist playlist,
  ) {
    showDialog<void>(
      context: context,
      builder: (BuildContext dialogContext) => AlertDialog(
        title: const Text(AppStrings.playlistDeleteConfirmTitle),
        content: Text(AppStrings.playlistDeleteConfirmBody(playlist.name)),
        actions: <Widget>[
          TextButton(
            onPressed: () => Navigator.of(dialogContext).pop(),
            child: const Text(AppStrings.cancel),
          ),
          TextButton(
            onPressed: () {
              Navigator.of(dialogContext).pop();
              library.deletePlaylist(playlist.id);
              ref
                  .read(toastControllerProvider.notifier)
                  .show(AppStrings.playlistDeleted);
              context.go(Routes.libraryPlaylists);
            },
            child: const Text(AppStrings.playlistDelete),
          ),
        ],
      ),
    );
  }
}
