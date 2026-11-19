/// Lo que comparten «Duplicates» móvil (`admin_duplicates_view.dart`) y de
/// escritorio (`admin_duplicates_desktop_view.dart`): las reglas, no la
/// disposición. Qué fase se pinta, cómo sale una fila descartada, el aviso de
/// «Undo» de 5 s, el menú «Not a duplicate» y el texto de cada marca.
library;

import 'package:flutter/material.dart';

import '../../app/theme/app_colors.dart';
import '../../app/theme/app_typography.dart';
import '../../state/admin_duplicate_artists.dart';
import '../../state/admin_duplicates.dart';
import '../../ui/strings/app_strings.dart';

bool isDuplicatesMotionReduced(BuildContext context) =>
    MediaQuery.disableAnimationsOf(context) ||
    View.of(context).platformDispatcher.accessibilityFeatures.reduceMotion;

enum DuplicatesPhase { loading, failed, empty, list }

/// Qué estado de 02 toca pintar. Mientras la primera página no ha llegado, o
/// los descartes dejaron la lista vacía con más páginas detrás, es carga.
DuplicatesPhase duplicatesPhase(DuplicatesState state) => _phaseOf(
  load: state.load,
  hasNoRows: state.pairs.isEmpty,
  hasMorePages: state.nextCursor != null,
);

/// Lo mismo para la pestaña Artists. Se mira `pairs` y no `isEmpty` del estado:
/// `isEmpty` descuenta las filas que están saliendo y pintaría «vacío» antes de
/// que acabe la animación del último descarte.
DuplicatesPhase artistDuplicatesPhase(ArtistDuplicatesState state) => _phaseOf(
  load: state.load,
  hasNoRows: state.pairs.isEmpty,
  hasMorePages: state.nextCursor != null,
);

DuplicatesPhase _phaseOf({
  required DuplicatesLoad load,
  required bool hasNoRows,
  required bool hasMorePages,
}) {
  if (load == DuplicatesLoad.failed) {
    return DuplicatesPhase.failed;
  }
  if (load == DuplicatesLoad.loading || (hasNoRows && hasMorePages)) {
    return DuplicatesPhase.loading;
  }
  return hasNoRows ? DuplicatesPhase.empty : DuplicatesPhase.list;
}

/// El texto persistente de una marca sobre una fila (guía R3/R4).
String duplicateMarkText(DuplicateMark mark) => switch (mark) {
  DuplicateMark.dismissFailed => AppStrings.duplicatesDismissFailed,
  DuplicateMark.undoFailed => AppStrings.duplicatesUndoFailed,
  DuplicateMark.changed => AppStrings.duplicatesPairChangedRow,
};

enum DuplicateRowAction { compare, notDuplicate }

final TextStyle _menuStyle = AppTypography.body.copyWith(
  fontSize: 13.5,
  fontWeight: FontWeight.w600,
  color: AppColors.textPrimary,
);

/// El menú «⋯» de una fila, anclado bajo el control [anchor].
Future<DuplicateRowAction?> showDuplicateRowMenu(BuildContext anchor) {
  final RenderBox box = anchor.findRenderObject()! as RenderBox;
  final RenderBox overlay =
      Overlay.of(anchor).context.findRenderObject()! as RenderBox;
  final Offset origin = box.localToGlobal(Offset.zero, ancestor: overlay);
  return showMenu<DuplicateRowAction>(
    context: anchor,
    color: AppColors.rowMenuSurface,
    shape: RoundedRectangleBorder(
      borderRadius: BorderRadius.circular(14),
      side: const BorderSide(color: AppColors.ghostBorder),
    ),
    position: RelativeRect.fromLTRB(
      origin.dx,
      origin.dy + box.size.height,
      overlay.size.width - origin.dx - box.size.width,
      0,
    ),
    items: <PopupMenuEntry<DuplicateRowAction>>[
      PopupMenuItem<DuplicateRowAction>(
        value: DuplicateRowAction.compare,
        child: Text(AppStrings.duplicatesCompare, style: _menuStyle),
      ),
      PopupMenuItem<DuplicateRowAction>(
        value: DuplicateRowAction.notDuplicate,
        child: Text(AppStrings.duplicatesNotDuplicate, style: _menuStyle),
      ),
    ],
  );
}

const Duration _rowExitDuration = Duration(milliseconds: 260);

/// Envuelve una fila de par. Al empezar a salir ([isLeaving]) se desvanece, se
/// desliza 24 px y luego pliega su alto (02f); con movimiento reducido sale en
/// seco. Al acabar avisa con [onLeft].
class DuplicateRowExit extends StatefulWidget {
  const DuplicateRowExit({
    required this.isLeaving,
    required this.onLeft,
    required this.child,
    super.key,
  });

  final bool isLeaving;
  final VoidCallback onLeft;
  final Widget child;

  @override
  State<DuplicateRowExit> createState() => _DuplicateRowExitState();
}

class _DuplicateRowExitState extends State<DuplicateRowExit>
    with SingleTickerProviderStateMixin {
  late final AnimationController _exit = AnimationController(
    vsync: this,
    duration: _rowExitDuration,
  );

  bool _hasCheckedInitialLeaving = false;

  /// Una fila que nace ya saliendo (el par se fusionó con el panel abierto y la
  /// tabla se construye después) lee `MediaQuery`, que no se puede en
  /// `initState`.
  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (!_hasCheckedInitialLeaving) {
      _hasCheckedInitialLeaving = true;
      if (widget.isLeaving) {
        _startLeaving();
      }
    }
  }

  @override
  void didUpdateWidget(DuplicateRowExit old) {
    super.didUpdateWidget(old);
    if (!old.isLeaving && widget.isLeaving) {
      _startLeaving();
    } else if (old.isLeaving && !widget.isLeaving) {
      _exit.value = 0;
    }
  }

  void _startLeaving() {
    if (isDuplicatesMotionReduced(context)) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted && widget.isLeaving) {
          widget.onLeft();
        }
      });
      return;
    }
    _exit.forward(from: 0).whenComplete(() {
      if (mounted && widget.isLeaving) {
        widget.onLeft();
      }
    });
  }

  @override
  void dispose() {
    _exit.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return AnimatedBuilder(
      animation: _exit,
      builder: (BuildContext context, Widget? child) {
        final double t = _exit.value;
        final double slide = Curves.easeOut.transform((t / 0.55).clamp(0, 1));
        final double collapse = Curves.easeInOut.transform(
          ((t - 0.55) / 0.45).clamp(0, 1),
        );
        return ClipRect(
          child: Align(
            alignment: Alignment.topCenter,
            heightFactor: 1 - collapse,
            child: Opacity(
              opacity: 1 - 0.65 * slide,
              child: Transform.translate(
                offset: Offset(24 * slide, 0),
                child: child,
              ),
            ),
          ),
        );
      },
      child: widget.child,
    );
  }
}

/// El aviso de la maqueta (`.toast`, 02f): texto, «Undo» y una barra que se
/// vacía en 5 s. Con movimiento reducido la barra no se anima; el texto y el
/// botón dicen lo mismo. [compact] lo deja del ancho de su contenido (escritorio).
class DuplicateUndoNotice extends StatelessWidget {
  const DuplicateUndoNotice({
    required this.onUndo,
    this.compact = false,
    super.key,
  });

  final VoidCallback onUndo;
  final bool compact;

  @override
  Widget build(BuildContext context) {
    final bool reduced = isDuplicatesMotionReduced(context);
    final Widget message = Semantics(
      liveRegion: true,
      child: Text(
        AppStrings.duplicatesDismissedToast,
        style: AppTypography.body.copyWith(
          fontSize: 13,
          fontWeight: FontWeight.w600,
          color: AppColors.textPrimary,
        ),
      ),
    );
    return Container(
      constraints: const BoxConstraints(minHeight: 50),
      clipBehavior: Clip.antiAlias,
      decoration: BoxDecoration(
        color: AppColors.undoToastSurface,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: AppColors.ghostBorder),
      ),
      child: Stack(
        children: <Widget>[
          Padding(
            padding: const EdgeInsets.fromLTRB(16, 0, 8, 0),
            child: Row(
              mainAxisSize: compact ? MainAxisSize.min : MainAxisSize.max,
              children: <Widget>[
                if (compact) message else Expanded(child: message),
                if (compact) const SizedBox(width: 10),
                Semantics(
                  button: true,
                  label: AppStrings.duplicatesUndo,
                  child: GestureDetector(
                    behavior: HitTestBehavior.opaque,
                    onTap: onUndo,
                    child: Padding(
                      padding: const EdgeInsets.symmetric(
                        horizontal: 12,
                        vertical: 15,
                      ),
                      child: ExcludeSemantics(
                        child: Text(
                          AppStrings.duplicatesUndo,
                          style: AppTypography.body.copyWith(
                            fontSize: 13,
                            fontWeight: FontWeight.w800,
                            color: AppColors.blueLight,
                          ),
                        ),
                      ),
                    ),
                  ),
                ),
              ],
            ),
          ),
          if (!reduced)
            Positioned(
              left: 0,
              right: 0,
              bottom: 0,
              child: TweenAnimationBuilder<double>(
                tween: Tween<double>(begin: 1, end: 0),
                duration: duplicateUndoWindow,
                builder: (BuildContext context, double value, Widget? _) =>
                    Align(
                      alignment: Alignment.centerLeft,
                      child: FractionallySizedBox(
                        widthFactor: value,
                        child: Container(height: 3, color: AppColors.blueLight),
                      ),
                    ),
              ),
            ),
        ],
      ),
    );
  }
}
