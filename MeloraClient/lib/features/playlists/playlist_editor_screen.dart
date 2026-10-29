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
///
/// M9 C5 (`D-179`, `D-180`): todo contra el servidor. Quitar y reordenar son
/// inmediatos (optimistas, con vuelta atrás en el controlador); el nombre y la
/// descripción esperan al Save, que manda la revisión vigente como `If-Match`.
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
import '../../domain/track_list.dart';
import '../../state/playlists_controller.dart';
import '../../state/server_catalog_controller.dart';
import '../../state/toast_controller.dart';
import '../../ui/button_size.dart';
import '../../ui/empty_state.dart';
import '../../ui/field_box.dart';
import '../../ui/melora_sheet.dart';
import '../../ui/primary_button.dart';
import '../../ui/strings/app_strings.dart';
import '../../ui/track_row.dart';
import '../common/page_header.dart';
import '../common/page_layout.dart';
import '../detail/detail_scaffold.dart';
import '../profile/sub_page.dart';
import 'reorder_playlist_item.dart';

/// Errores de validación del formulario (`null` si el texto vale). Mismos
/// límites que el servidor (§2.1), para no ir a que los rechace.
({String? name, String? description}) _validate(
  String name,
  String description,
) {
  return (
    name: name.isEmpty
        ? AppStrings.playlistNameRequired
        : name.length > AppStrings.playlistNameMaxLength
        ? AppStrings.playlistNameTooLong
        : null,
    description: description.length > AppStrings.playlistDescriptionMaxLength
        ? AppStrings.playlistDescriptionTooLong
        : null,
  );
}

/// Crear una playlist nueva, con [initialTrackId] dentro si se da.
class PlaylistCreateScreen extends ConsumerStatefulWidget {
  const PlaylistCreateScreen({this.initialTrackId, super.key});

  final String? initialTrackId;

  @override
  ConsumerState<PlaylistCreateScreen> createState() =>
      _PlaylistCreateScreenState();
}

class _PlaylistCreateScreenState extends ConsumerState<PlaylistCreateScreen> {
  final TextEditingController _name = TextEditingController();
  final TextEditingController _description = TextEditingController();
  String? _nameError;
  String? _descriptionError;
  bool _isBusy = false;

  @override
  void dispose() {
    _name.dispose();
    _description.dispose();
    super.dispose();
  }

  Future<void> _create() async {
    if (_isBusy) {
      return;
    }
    final String name = _name.text.trim();
    final String description = _description.text.trim();
    final ({String? name, String? description}) problems = _validate(
      name,
      description,
    );
    if (problems.name != null || problems.description != null) {
      setState(() {
        _nameError = problems.name;
        _descriptionError = problems.description;
      });
      return;
    }
    _isBusy = true;
    final PlaylistsResult<PlaylistSummary> result = await ref
        .read(playlistsControllerProvider.notifier)
        .create(
          name: name,
          description: description.isEmpty ? null : description,
          initialTrackId: widget.initialTrackId,
        );
    _isBusy = false;
    if (!mounted) {
      return;
    }
    if (result is! PlaylistsSuccess<PlaylistSummary>) {
      ref
          .read(toastControllerProvider.notifier)
          .show(
            result is PlaylistsFailure<PlaylistSummary> &&
                    result.code == PlaylistsErrorCode.limitReached
                ? AppStrings.playlistLimitReached
                : AppStrings.playlistCreateFailed,
          );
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
          descriptionError: _descriptionError,
          autofocus: true,
          onChanged: () {
            if (_nameError != null || _descriptionError != null) {
              setState(() {
                _nameError = null;
                _descriptionError = null;
              });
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
    this.descriptionError,
    this.autofocus = false,
    this.onChanged,
  });

  final TextEditingController name;
  final TextEditingController description;
  final String? nameError;
  final String? descriptionError;
  final bool autofocus;
  final VoidCallback? onChanged;

  Widget _error(String message) => Padding(
    padding: const EdgeInsets.only(top: 7),
    child: Text(
      message,
      style: AppTypography.caption.copyWith(color: AppColors.errorLight),
    ),
  );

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
          onChanged: (_) => onChanged?.call(),
        ),
        if (nameError != null) _error(nameError!),
        const SizedBox(height: 16),
        const FieldLabel(AppStrings.playlistDescriptionLabel),
        const SizedBox(height: 9),
        FieldBox(
          controller: description,
          hasError: descriptionError != null,
          onChanged: (_) => onChanged?.call(),
        ),
        if (descriptionError != null) _error(descriptionError!),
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
  bool _isSaving = false;
  bool _isDeleting = false;
  String? _nameError;
  String? _descriptionError;

  /// Hubo un 409 y todavía no ha llegado el detalle recargado: los campos se
  /// rellenan con él, no con el aviso (la recarga espera a que se vacíe la fila
  /// de escrituras).
  bool _awaitingServerVersion = false;

  /// Ya se vio empezar la recarga posterior al 409. Sin esto, cualquier cambio
  /// optimista de la lista (quitar, mover) se tomaría por el detalle recargado.
  bool _serverVersionRequested = false;

  @override
  void initState() {
    super.initState();
    // Recarga al abrir (D-182): la revisión que se mande en el Save tiene que
    // ser la que el servidor tiene ahora.
    Future<void>.microtask(() {
      if (mounted) {
        unawaited(
          ref
              .read(playlistsControllerProvider.notifier)
              .openDetail(widget.playlistId),
        );
      }
    });
  }

  @override
  void dispose() {
    if (_initialised) {
      _name.dispose();
      _description.dispose();
    }
    super.dispose();
  }

  /// Tras un 409 el usuario ya fue avisado de que la playlist cambió en otro
  /// sitio: lo no guardado se descarta y los campos pasan a la versión del
  /// servidor. Si no, el siguiente Save la pisaría sin que se entere. Una
  /// recarga normal no entra aquí: pisaría lo que está escribiendo.
  void _followServerAfterConflict(
    PlaylistsState? previous,
    PlaylistsState next,
  ) {
    if (previous != null &&
        next.conflictCount > previous.conflictCount &&
        next.lastConflictPlaylistId == widget.playlistId) {
      _awaitingServerVersion = true;
      _serverVersionRequested = false;
    }
    if (!_awaitingServerVersion || !_initialised) {
      return;
    }
    final PlaylistDetailState? current = next.details[widget.playlistId];
    if (current == null) {
      return;
    }
    if (current.isLoading) {
      _serverVersionRequested = true;
      return;
    }
    final PlaylistDetail? reloaded = current.detail;
    final PlaylistDetail? earlier =
        previous?.details[widget.playlistId]?.detail;
    if (reloaded == null || identical(reloaded, earlier)) {
      // La recarga se descartó o falló: el reintento volverá a pasar por aquí.
      _serverVersionRequested = false;
      return;
    }
    if (!_serverVersionRequested) {
      return;
    }
    _awaitingServerVersion = false;
    _serverVersionRequested = false;
    _name.text = reloaded.summary.name;
    _description.text = reloaded.summary.description ?? '';
    setState(() {
      _nameError = null;
      _descriptionError = null;
    });
  }

  Future<void> _save(PlaylistSummary playlist) async {
    if (_isSaving) {
      return;
    }
    final String name = _name.text.trim();
    final String description = _description.text.trim();
    final ({String? name, String? description}) problems = _validate(
      name,
      description,
    );
    if (problems.name != null || problems.description != null) {
      setState(() {
        _nameError = problems.name;
        _descriptionError = problems.description;
      });
      return;
    }
    _isSaving = true;
    final ToastController toast = ref.read(toastControllerProvider.notifier);
    final PlaylistsErrorCode? failure = await ref
        .read(playlistsControllerProvider.notifier)
        .update(
          playlist.id,
          name: name,
          description: (value: description.isEmpty ? null : description),
        );
    _isSaving = false;
    if (!mounted) {
      return;
    }
    if (failure == PlaylistsErrorCode.revisionConflict) {
      // El aviso ya lo dio el controlador al detectar el 409.
      return;
    }
    if (failure != null) {
      toast.show(AppStrings.playlistSaveFailed);
      return;
    }
    toast.show(AppStrings.playlistSaved);
    context.pop();
  }

  Future<void> _remove(String itemId) async {
    // El toast se toma antes del `await`: el fallo puede llegar con la pantalla
    // ya desmontada y `ref` ya no se puede usar.
    final ToastController toast = ref.read(toastControllerProvider.notifier);
    final PlaylistsErrorCode? failure = await ref
        .read(playlistsControllerProvider.notifier)
        .removeItem(widget.playlistId, itemId);
    if (failure != null && failure != PlaylistsErrorCode.revisionConflict) {
      toast.show(AppStrings.playlistActionFailed);
    }
  }

  Future<void> _move(
    int oldIndex,
    int newIndex,
    List<PlaylistEntry> items,
    List<UnresolvedPlaylistItem> unresolved,
  ) async {
    await reorderPlaylistItem(
      ref,
      playlistId: widget.playlistId,
      items: items,
      unresolved: unresolved,
      oldIndex: oldIndex,
      newIndex: newIndex,
    );
  }

  @override
  Widget build(BuildContext context) {
    final PlaylistsState state = ref.watch(playlistsControllerProvider);
    ref.listen<PlaylistsState>(
      playlistsControllerProvider,
      _followServerAfterConflict,
    );
    final PlaylistDetailState? loaded = state.details[widget.playlistId];
    final PlaylistSummary? playlist =
        loaded?.detail?.summary ??
        ref
            .read(playlistsControllerProvider.notifier)
            .summaryOf(widget.playlistId);

    if (state.deletedIds.contains(widget.playlistId) ||
        loaded?.error == PlaylistsErrorCode.notFound ||
        (playlist == null && state.hasLoaded && loaded?.isLoading != true)) {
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
    if (loaded?.detail == null && loaded?.error != null) {
      return const SubPage(
        title: AppStrings.playlistEdit,
        largeTitle: true,
        children: <Widget>[
          EmptyState(
            icon: Icons.cloud_off_outlined,
            title: AppStrings.playlistLoadFailed,
            shell: MeloraShell.mobile,
          ),
        ],
      );
    }
    if (playlist == null) {
      return const Scaffold(
        backgroundColor: AppColors.app,
        body: Center(child: CircularProgressIndicator()),
      );
    }

    if (!_initialised) {
      _name = TextEditingController(text: playlist.name);
      _description = TextEditingController(text: playlist.description ?? '');
      _initialised = true;
    }

    final bool isLoadingItems = loaded?.detail == null;
    final List<PlaylistEntry> items =
        loaded?.detail?.items ?? const <PlaylistEntry>[];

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
                    trailing: _SavePill(onTap: () => _save(playlist)),
                  ),
                  const SizedBox(height: 20),
                  _PlaylistFields(
                    name: _name,
                    description: _description,
                    nameError: _nameError,
                    descriptionError: _descriptionError,
                    onChanged: () {
                      // Lo que escribe tras el aviso es más reciente que la
                      // versión del servidor que aún no llegó (o que no llegará
                      // si la recarga falla): ya no se pisa.
                      _awaitingServerVersion = false;
                      if (_nameError != null || _descriptionError != null) {
                        setState(() {
                          _nameError = null;
                          _descriptionError = null;
                        });
                      }
                    },
                  ),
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
            if (isLoadingItems)
              const SliverToBoxAdapter(
                child: Padding(
                  padding: EdgeInsets.symmetric(vertical: 24),
                  child: Center(child: CircularProgressIndicator()),
                ),
              ),
            SliverPadding(
              padding: const EdgeInsets.symmetric(horizontal: pageSideGap),
              sliver: SliverReorderableList(
                itemCount: items.length,
                onReorder: (int oldIndex, int newIndex) => unawaited(
                  _move(
                    oldIndex,
                    newIndex,
                    items,
                    loaded?.detail?.unresolvedItems ??
                        const <UnresolvedPlaylistItem>[],
                  ),
                ),
                itemBuilder: (BuildContext context, int index) {
                  final PlaylistEntry entry = items[index];
                  return _EditorRow(
                    // Dos ítems de la misma pista son filas distintas (D-175).
                    key: ValueKey<String>(entry.itemId),
                    index: index,
                    item: trackListItemFromResponse(entry.row),
                    onRemove: () => unawaited(_remove(entry.itemId)),
                  );
                },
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
                  onPressed: () => _confirmDelete(context, playlist),
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }

  /// Borrar es destructivo, así que **siempre** pasa por confirmación.
  void _confirmDelete(BuildContext context, PlaylistSummary playlist) {
    final PlaylistsController controller = ref.read(
      playlistsControllerProvider.notifier,
    );
    final ToastController toast = ref.read(toastControllerProvider.notifier);
    showMeloraSheet<void>(
      context: context,
      title: AppStrings.playlistDeleteConfirmTitle,
      subtitle: AppStrings.playlistDeleteConfirmBody(playlist.name),
      children: <Widget>[
        SheetRow(
          title: AppStrings.playlistDelete,
          destructive: true,
          onTap: () {
            // Dos toques antes de que la hoja termine de cerrarse harían dos
            // `pop`, y el segundo se llevaría otra ruta.
            if (_isDeleting) {
              return;
            }
            _isDeleting = true;
            closeMeloraSheet(context);
            // Se vuelve al índice al momento; si el servidor falla, el
            // controlador restaura la lista y aquí se avisa. `go` y no un
            // reemplazo: en móvil el editor está encima de la playlist
            // borrada, y reemplazarlo dejaría "atrás" apuntando a ella.
            context.go(Routes.libraryPlaylists);
            unawaited(_delete(controller, toast, playlist.id));
          },
        ),
      ],
    );
  }

  Future<void> _delete(
    PlaylistsController controller,
    ToastController toast,
    String playlistId,
  ) async {
    final PlaylistsErrorCode? failure = await controller.delete(playlistId);
    if (failure == null || failure == PlaylistsErrorCode.notFound) {
      toast.show(AppStrings.playlistDeleted);
    } else {
      toast.show(AppStrings.playlistDeleteFailed);
    }
  }
}

/// Fila del editor (M:L797-808, como la de la cola): asa de tres rayas, la fila
/// de pista y "✕".
class _EditorRow extends ConsumerWidget {
  const _EditorRow({
    required this.index,
    required this.item,
    required this.onRemove,
    super.key,
  });

  final int index;
  final TrackListItem item;
  final VoidCallback onRemove;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    return Material(
      type: MaterialType.transparency,
      child: Row(
        children: <Widget>[
          ReorderableDragStartListener(
            index: index,
            child: const SizedBox(
              width: 20,
              height: 48,
              child: Column(
                mainAxisAlignment: MainAxisAlignment.center,
                children: <Widget>[
                  _GripLine(),
                  SizedBox(height: 3),
                  _GripLine(),
                  SizedBox(height: 3),
                  _GripLine(),
                ],
              ),
            ),
          ),
          const SizedBox(width: 11),
          Expanded(
            child: TrackRow(
              item: item,
              isNowPlaying: false,
              onAction: (TrackAction action) =>
                  handleTrackAction(context, ref, item, action),
            ),
          ),
          const SizedBox(width: 11),
          Semantics(
            button: true,
            label: AppStrings.queueRemove,
            child: GestureDetector(
              onTap: onRemove,
              child: Container(
                width: 36,
                height: 36,
                decoration: const BoxDecoration(
                  color: AppColors.ghostFill,
                  shape: BoxShape.circle,
                ),
                child: const Icon(
                  Icons.close_rounded,
                  size: 15,
                  color: AppColors.textMuted,
                ),
              ),
            ),
          ),
        ],
      ),
    );
  }
}

class _GripLine extends StatelessWidget {
  const _GripLine();

  @override
  Widget build(BuildContext context) {
    return Container(
      width: 12,
      height: 2,
      decoration: BoxDecoration(
        color: const Color(0xFF4E5372),
        borderRadius: BorderRadius.circular(2),
      ),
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
