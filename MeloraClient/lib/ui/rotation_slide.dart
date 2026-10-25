/// Envuelve una fila de Downloads para que, cuando una rotacion la cambia de
/// sitio (M15 U3b, D-240, guia R8), se deslice desde donde estaba en vez de
/// saltar, y para que la fila tocada se mantenga a la vista.
///
/// Solo anima cuando **se pone una rotacion optimista nueva** (cambia el token
/// de la ultima entrada de `rotationOptimismProvider`). Cualquier otro cambio de
/// posicion (una fila que termina y desaparece, un desplazamiento de la lista)
/// sigue siendo instantaneo, como antes.
///
/// La posicion de partida se anota al recibir el token, antes de que la lista
/// recoloque las filas, y el desplazamiento se calcula en el primer pintado
/// siguiente: asi ese primer fotograma ya pinta la fila en su sitio viejo y no
/// hay un destello en el sitio nuevo. Fuera de ese pintado, `paint` no calcula
/// nada.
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

  /// Token de la ultima rotacion que esta fila ha visto. Una fila que nace con
  /// una rotacion ya puesta no la anima: no tiene sitio viejo.
  int? _seenToken;

  /// Sube con cada cambio de la ultima rotacion (nueva o revertida): el render
  /// object anota la posicion de partida cuando lo ve cambiar.
  int _armSerial = 0;

  late ScrollableState? _scrollable;
  bool _reduceMotion = false;

  @override
  void initState() {
    super.initState();
    _seenToken = _newestToken(ref.read(rotationOptimismProvider));
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _scrollable = Scrollable.maybeOf(context);
  }

  @override
  void dispose() {
    _slide.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final int? newest = ref.watch(
      rotationOptimismProvider.select(_newestToken),
    );
    if (newest != _seenToken) {
      _seenToken = newest;
      // También al quedarse sin rotaciones: una que falla y se revierte desliza
      // la fila de vuelta igual que cuando falla la segunda de dos.
      _armSerial++;
    }
    _reduceMotion =
        MediaQuery.disableAnimationsOf(context) ||
        View.of(context).platformDispatcher.accessibilityFeatures.reduceMotion;
    return _SlideBox(
      animation: _slide,
      armToken: _armSerial,
      currentOffset: _currentOffset,
      scrollPixels: () => _scrollable?.position.pixels ?? 0,
      onMoved: _onMoved,
      child: widget.child,
    );
  }

  double _currentOffset() => _isStartPending
      ? _startOffset
      : _startOffset * (1 - Curves.easeInOut.transform(_slide.value));

  /// Llamado desde el primer pintado tras poner una rotacion: la fila ha
  /// cambiado de sitio [delta] puntos (positivo: estaba mas abajo).
  void _onMoved(double delta) {
    final bool shouldSlide = !_reduceMotion;
    if (shouldSlide) {
      // Si ya iba deslizandose, parte de donde se ve ahora y no de donde
      // estaba su sitio, para que una segunda rotacion no la haga saltar.
      _startOffset = delta + _currentOffset();
      _isStartPending = true;
    }
    final bool isRotatedRow =
        ref.read(rotationOptimismProvider).lastOrNull?.rowKey == widget.rowKey;
    SchedulerBinding.instance.addPostFrameCallback((_) {
      if (!mounted) {
        return;
      }
      if (shouldSlide) {
        _isStartPending = false;
        _slide.forward(from: 0);
      }
      if (isRotatedRow) {
        _keepInView();
      }
    });
  }

  void _keepInView() {
    final ScrollableState? scrollable = _scrollable;
    final RenderObject? row = context.findRenderObject();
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
      duration: _reduceMotion ? Duration.zero : _scrollIntoViewDuration,
      curve: Curves.easeInOut,
    );
  }
}

int? _newestToken(List<RotationEntry> entries) =>
    entries.isEmpty ? null : entries.last.token;

class _SlideBox extends SingleChildRenderObjectWidget {
  const _SlideBox({
    required this.animation,
    required this.armToken,
    required this.currentOffset,
    required this.scrollPixels,
    required this.onMoved,
    required super.child,
  });

  final Animation<double> animation;
  final int? armToken;
  final double Function() currentOffset;
  final double Function() scrollPixels;
  final void Function(double delta) onMoved;

  @override
  RenderObject createRenderObject(BuildContext context) => _RenderSlideBox(
    animation: animation,
    armToken: armToken,
    currentOffset: currentOffset,
    scrollPixels: scrollPixels,
    onMoved: onMoved,
  );

  @override
  void updateRenderObject(BuildContext context, _RenderSlideBox renderObject) {
    renderObject
      ..currentOffset = currentOffset
      ..scrollPixels = scrollPixels
      ..onMoved = onMoved
      ..armToken = armToken;
  }
}

class _RenderSlideBox extends RenderProxyBox {
  _RenderSlideBox({
    required this.animation,
    required int? armToken,
    required this.currentOffset,
    required this.scrollPixels,
    required this.onMoved,
  }) : _armToken = armToken;

  final Animation<double> animation;
  double Function() currentOffset;
  double Function() scrollPixels;
  void Function(double delta) onMoved;

  int? _armToken;

  /// Posicion vertical dentro del contenido de la lista (no cambia al
  /// desplazar) anotada al armar; `null` si no hay un movimiento por medir.
  double? _baselineY;

  /// Anota ya el sitio viejo: se llama al reconstruir, antes de que la lista
  /// recoloque las filas. Una fila aun sin colocar no tiene sitio viejo.
  set armToken(int? value) {
    if (value == _armToken) {
      return;
    }
    _armToken = value;
    if (value != null && attached && hasSize) {
      _baselineY = _contentY();
      markNeedsPaint();
      // Una fila que no se pinta en este fotograma (fuera de la vista) no
      // consume la posicion anotada: se descarta para que un cambio posterior,
      // ajeno a la rotacion, no la tome por suya.
      SchedulerBinding.instance.addPostFrameCallback((_) => _baselineY = null);
    }
  }

  double _contentY() => localToGlobal(Offset.zero).dy + scrollPixels();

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
    final double? baseline = _baselineY;
    if (baseline != null) {
      _baselineY = null;
      final double delta = baseline - _contentY();
      if (delta.abs() >= 0.5) {
        onMoved(delta);
      }
    }
    super.paint(context, offset + Offset(0, currentOffset()));
  }
}
