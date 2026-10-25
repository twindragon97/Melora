/// Envuelve una fila de Downloads para que, cuando una rotacion la cambia de
/// sitio (M15 U3b, D-240, guia R8), se deslice desde donde estaba en vez de
/// saltar, y para que la fila tocada se mantenga a la vista.
///
/// Solo anima mientras hay una rotacion optimista puesta: otros cambios de
/// posicion (una fila que termina y desaparece) siguen siendo instantaneos,
/// como antes.
///
/// El desplazamiento se calcula al pintar, no despues: asi el primer fotograma
/// con la fila ya movida la pinta aun en su sitio viejo y no hay un destello en
/// el sitio nuevo.
library;

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/scheduler.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../state/rotation_optimism.dart';

/// R8: las filas que se apartan se mueven en ~100 ms con easing.
const Duration rotationSlideDuration = Duration(milliseconds: 120);

/// Lo que dura el desplazamiento de la lista para dejar la fila a la vista.
const Duration _scrollIntoViewDuration = Duration(milliseconds: 200);

class RotationSlide extends ConsumerStatefulWidget {
  const RotationSlide({required this.rowKey, required this.child, super.key});

  /// `DownloadListRow.key` de la fila.
  final String rowKey;
  final Widget child;

  @override
  ConsumerState<RotationSlide> createState() => _RotationSlideState();
}

class _RotationSlideState extends ConsumerState<RotationSlide>
    with SingleTickerProviderStateMixin {
  late final AnimationController _slide = AnimationController(
    vsync: this,
    duration: rotationSlideDuration,
  );

  /// Cuanto hay que desplazar la fila al empezar para que parezca no haberse
  /// movido; el deslizamiento lo lleva a 0.
  double _startOffset = 0;

  /// Entre detectar el movimiento (al pintar) y arrancar la animacion (tras el
  /// fotograma) la fila se pinta en su sitio viejo.
  bool _isStartPending = false;

  @override
  void dispose() {
    _slide.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return _SlideBox(
      animation: _slide,
      currentOffset: () => _isStartPending
          ? _startOffset
          : _startOffset * (1 - Curves.easeInOut.transform(_slide.value)),
      scrollPixels: () => Scrollable.maybeOf(context)?.position.pixels ?? 0,
      onMoved: _onMoved,
      child: widget.child,
    );
  }

  /// Llamado desde el pintado: la fila ha cambiado de sitio [delta] puntos
  /// (positivo: estaba mas abajo).
  void _onMoved(double delta) {
    final List<RotationEntry> rotations = ref.read(rotationOptimismProvider);
    final bool isRotating = rotations.isNotEmpty;
    final bool isRotatedRow = rotations.any(
      (RotationEntry e) => e.rowKey == widget.rowKey,
    );
    final bool reduceMotion =
        MediaQuery.disableAnimationsOf(context) ||
        View.of(context).platformDispatcher.accessibilityFeatures.reduceMotion;
    final bool shouldSlide = isRotating && !reduceMotion;
    if (shouldSlide) {
      _startOffset = delta;
      _isStartPending = true;
    }
    SchedulerBinding.instance.addPostFrameCallback((_) {
      if (!mounted) {
        return;
      }
      if (shouldSlide) {
        _isStartPending = false;
        _slide.forward(from: 0);
      }
      if (isRotatedRow) {
        _keepInView(reduceMotion: reduceMotion);
      }
    });
  }

  void _keepInView({required bool reduceMotion}) {
    final RenderObject? row = context.findRenderObject();
    final ScrollableState? scrollable = Scrollable.maybeOf(context);
    final RenderObject? viewport = scrollable?.context.findRenderObject();
    if (row is! RenderBox || viewport is! RenderBox || !row.hasSize) {
      return;
    }
    final double top = row.localToGlobal(Offset.zero, ancestor: viewport).dy;
    final bool isInView =
        top >= 0 && top + row.size.height <= viewport.size.height;
    if (isInView) {
      return;
    }
    Scrollable.ensureVisible(
      context,
      alignment: 0.5,
      duration: reduceMotion ? Duration.zero : _scrollIntoViewDuration,
      curve: Curves.easeInOut,
    );
  }
}

class _SlideBox extends SingleChildRenderObjectWidget {
  const _SlideBox({
    required this.animation,
    required this.currentOffset,
    required this.scrollPixels,
    required this.onMoved,
    required super.child,
  });

  final Animation<double> animation;
  final double Function() currentOffset;
  final double Function() scrollPixels;
  final void Function(double delta) onMoved;

  @override
  RenderObject createRenderObject(BuildContext context) => _RenderSlideBox(
    animation: animation,
    currentOffset: currentOffset,
    scrollPixels: scrollPixels,
    onMoved: onMoved,
  );

  @override
  void updateRenderObject(BuildContext context, _RenderSlideBox renderObject) {
    renderObject
      ..currentOffset = currentOffset
      ..scrollPixels = scrollPixels
      ..onMoved = onMoved;
  }
}

class _RenderSlideBox extends RenderProxyBox {
  _RenderSlideBox({
    required this.animation,
    required this.currentOffset,
    required this.scrollPixels,
    required this.onMoved,
  });

  final Animation<double> animation;
  double Function() currentOffset;
  double Function() scrollPixels;
  void Function(double delta) onMoved;

  /// Posicion vertical dentro del contenido de la lista (no cambia al
  /// desplazar) en el ultimo pintado.
  double? _lastContentY;

  @override
  void attach(PipelineOwner owner) {
    super.attach(owner);
    animation.addListener(markNeedsPaint);
  }

  @override
  void detach() {
    animation.removeListener(markNeedsPaint);
    super.detach();
  }

  @override
  void paint(PaintingContext context, Offset offset) {
    final double contentY = localToGlobal(Offset.zero).dy + scrollPixels();
    final double? previousY = _lastContentY;
    _lastContentY = contentY;
    if (previousY != null && (previousY - contentY).abs() >= 0.5) {
      onMoved(previousY - contentY);
    }
    super.paint(context, offset + Offset(0, currentOffset()));
  }
}
