import 'dart:typed_data';

import 'package:flutter/material.dart';

import '../app/theme/app_colors.dart';
import '../app/theme/app_typography.dart';
import '../app/theme/melora_shell.dart';
import 'melora_toggle.dart';

enum _SettingsRowKind { label, value, toggle, navigable }

/// Descripción de una fila de [SettingsGroup].
///
/// No es un widget: es el contrato de datos que consume `SettingsGroup`
/// para dibujar cada fila (etiqueta + subtítulo, valor a la derecha,
/// interruptor o acción navegable), incluido el caso de fila deshabilitada
/// con motivo.
///
/// Las filas de personas y sesiones del prototipo (`tagRow`, M:L1208) llevan
/// además un cuadrado con iniciales delante y una etiqueta de color detrás.
class SettingsRow {
  const SettingsRow.label({
    required this.label,
    this.subtitle,
    this.leadingInitials,
    this.leadingGradient,
    this.leadingImageBytes,
    this.tag,
    this.tagColor,
    this.isTagPlainText = false,
    this.onTap,
    this.isDimmed = false,
    this.labelColor,
    this.showChevron = false,
    this.warning,
  }) : _kind = _SettingsRowKind.label,
       value = null,
       toggleValue = null,
       onToggleChanged = null,
       disabledReason = null;

  const SettingsRow.value({
    required this.label,
    required this.value,
    this.subtitle,
    this.onTap,
  }) : _kind = _SettingsRowKind.value,
       warning = null,
       isTagPlainText = false,
       labelColor = null,
       showChevron = false,
       toggleValue = null,
       onToggleChanged = null,
       disabledReason = null,
       isDimmed = false,
       leadingInitials = null,
       leadingGradient = null,
       leadingImageBytes = null,
       tag = null,
       tagColor = null;

  const SettingsRow.toggle({
    required this.label,
    required this.toggleValue,
    required this.onToggleChanged,
    this.subtitle,
    this.disabledReason,
  }) : _kind = _SettingsRowKind.toggle,
       warning = null,
       isTagPlainText = false,
       labelColor = null,
       showChevron = false,
       value = null,
       onTap = null,
       isDimmed = false,
       leadingInitials = null,
       leadingGradient = null,
       leadingImageBytes = null,
       tag = null,
       tagColor = null;

  const SettingsRow.navigable({
    required this.label,
    required this.onTap,
    this.subtitle,
    this.value,
    this.disabledReason,
    this.warning,
  }) : _kind = _SettingsRowKind.navigable,
       isTagPlainText = false,
       labelColor = null,
       showChevron = false,
       toggleValue = null,
       onToggleChanged = null,
       isDimmed = false,
       leadingInitials = null,
       leadingGradient = null,
       leadingImageBytes = null,
       tag = null,
       tagColor = null;

  final _SettingsRowKind _kind;
  final String label;
  final String? subtitle;
  final String? value;
  final VoidCallback? onTap;
  final bool? toggleValue;
  final ValueChanged<bool>? onToggleChanged;
  final String? leadingInitials;
  final Gradient? leadingGradient;

  /// Foto de la cuenta; si no se puede decodificar queda el cuadrado con
  /// iniciales.
  final Uint8List? leadingImageBytes;
  final String? tag;
  final Color? tagColor;

  /// La etiqueta se pinta como texto de acción sin píldora (D09 escritorio:
  /// «Change» en azul); en móvil sigue siendo la píldora.
  final bool isTagPlainText;

  /// Color del título cuando no es el habitual (acción destructiva, D09).
  final Color? labelColor;

  /// Pinta el `›` al final aunque no haya `onTap`: el marco lo dibuja en filas
  /// que todavía no navegan (cuentas de la cola, hasta M24c-4).
  final bool showChevron;

  /// Aviso aparte, en ámbar y con icono, a la derecha de la fila (el «dot» de
  /// D02b). No sustituye al subtítulo.
  final String? warning;

  /// Fila de etiqueta que se pinta atenuada y no responde (p. ej. una función
  /// que aún no existe, con su etiqueta «Coming soon»).
  final bool isDimmed;

  /// Motivo mostrado cuando la fila está deshabilitada (interruptor sin
  /// `onToggleChanged` o acción navegable con motivo).
  final String? disabledReason;

  bool get _isDisabled {
    switch (_kind) {
      case _SettingsRowKind.toggle:
        return onToggleChanged == null;
      case _SettingsRowKind.navigable:
        return onTap == null || disabledReason != null;
      case _SettingsRowKind.label:
        return isDimmed;
      case _SettingsRowKind.value:
        return false;
    }
  }

  VoidCallback? get _effectiveOnTap {
    if (_isDisabled) {
      return null;
    }
    if (_kind == _SettingsRowKind.toggle) {
      return () => onToggleChanged!(!(toggleValue ?? false));
    }
    return onTap;
  }
}

/// Grupo de ajustes del prototipo (M:L580-612, L626-650): rótulo en mayúsculas
/// y una tarjeta de radio 18 con las filas separadas por una línea tenue.
class SettingsGroup extends StatelessWidget {
  const SettingsGroup({
    required this.rows,
    required this.shell,
    this.title,
    super.key,
  });

  final String? title;
  final List<SettingsRow> rows;
  final MeloraShell shell;

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      mainAxisSize: MainAxisSize.min,
      children: <Widget>[
        if (title != null && title!.isNotEmpty) ...<Widget>[
          Text(
            title!.toUpperCase(),
            style: AppTypography.overline.copyWith(color: AppColors.textFaint),
          ),
          const SizedBox(height: 9),
        ],
        ClipRRect(
          borderRadius: BorderRadius.circular(18),
          child: DecoratedBox(
            decoration: BoxDecoration(
              color: AppColors.surface,
              borderRadius: BorderRadius.circular(18),
              border: Border.all(color: AppColors.cardBorder),
            ),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: <Widget>[
                for (int i = 0; i < rows.length; i++)
                  _SettingsRowTile(
                    row: rows[i],
                    showDivider: i != rows.length - 1,
                  ),
              ],
            ),
          ),
        ),
      ],
    );
  }
}

/// Cuadrado de 36 px de las filas de personas (`.av` del prototipo): la foto
/// si hay [imageBytes] y, si no, las iniciales sobre el degradado.
class AccountTile extends StatelessWidget {
  const AccountTile({
    required this.initials,
    this.gradient,
    this.imageBytes,
    this.isBig = false,
    super.key,
  });

  final String initials;
  final Gradient? gradient;
  final Uint8List? imageBytes;

  /// `.av.big` del prototipo: círculo de 64 px con iniciales de 24.
  final bool isBig;

  /// Lado del avatar grande en el prototipo.
  static const double bigSize = 64;

  @override
  Widget build(BuildContext context) {
    final double size = isBig ? bigSize : 36;
    final double radius = isBig ? bigSize / 2 : 11;
    final Widget initialsBox = Container(
      width: size,
      height: size,
      alignment: Alignment.center,
      decoration: BoxDecoration(
        gradient: gradient,
        borderRadius: BorderRadius.circular(radius),
      ),
      child: Text(
        initials,
        style: AppTypography.coverInitials.copyWith(fontSize: isBig ? 24 : 12),
      ),
    );
    final Uint8List? bytes = imageBytes;
    if (bytes == null) {
      return initialsBox;
    }
    return ClipRRect(
      borderRadius: BorderRadius.circular(radius),
      child: Image.memory(
        bytes,
        width: size,
        height: size,
        cacheWidth: (size * MediaQuery.devicePixelRatioOf(context) * 2).round(),
        fit: BoxFit.cover,
        gaplessPlayback: true,
        excludeFromSemantics: true,
        errorBuilder: (_, _, _) => initialsBox,
      ),
    );
  }
}

/// `.chev` de los marcos (`#6F748F`, 700 16px): decorativo, no lo lee el
/// lector de pantalla.
class AccountChevron extends StatelessWidget {
  const AccountChevron({super.key});

  @override
  Widget build(BuildContext context) {
    return const ExcludeSemantics(
      child: Text(
        '›',
        style: TextStyle(
          color: AppColors.textFaint,
          fontSize: 16,
          fontWeight: FontWeight.w700,
        ),
      ),
    );
  }
}

class _SettingsRowTile extends StatelessWidget {
  const _SettingsRowTile({required this.row, required this.showDivider});

  final SettingsRow row;
  final bool showDivider;

  @override
  Widget build(BuildContext context) {
    final Color labelColor = row._isDisabled
        ? AppColors.textDisabled
        : row.labelColor ?? AppColors.textPrimary;
    final String? supportText = row.disabledReason ?? row.subtitle;
    final Widget? trailing = _trailing();

    final Widget content = Container(
      constraints: const BoxConstraints(minHeight: 56),
      padding: const EdgeInsets.symmetric(horizontal: 15, vertical: 10),
      decoration: showDivider
          ? const BoxDecoration(
              border: Border(bottom: BorderSide(color: AppColors.rowDivider)),
            )
          : null,
      child: Row(
        children: <Widget>[
          if (row.leadingInitials != null) ...<Widget>[
            AccountTile(
              initials: row.leadingInitials!,
              gradient: row.leadingGradient,
              imageBytes: row.leadingImageBytes,
            ),
            const SizedBox(width: 12),
          ],
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              mainAxisSize: MainAxisSize.min,
              children: <Widget>[
                Text(
                  row.label,
                  style: AppTypography.listTitle.copyWith(color: labelColor),
                ),
                if (supportText != null && supportText.isNotEmpty) ...<Widget>[
                  const SizedBox(height: 3),
                  Text(
                    supportText,
                    style: AppTypography.caption.copyWith(
                      fontSize: 12,
                      height: 1.4,
                    ),
                  ),
                ],
              ],
            ),
          ),
          if (trailing != null) ...<Widget>[
            const SizedBox(width: 12),
            trailing,
          ],
          if (row.showChevron) ...<Widget>[
            const SizedBox(width: 12),
            const AccountChevron(),
          ],
        ],
      ),
    );

    final VoidCallback? onTap = row._effectiveOnTap;
    if (onTap == null) {
      // La atenuación sola no basta: el lector de pantalla debe oír que la
      // fila está desactivada.
      return row._kind == _SettingsRowKind.label && row.isDimmed
          ? Semantics(enabled: false, child: content)
          : content;
    }
    return Material(
      type: MaterialType.transparency,
      child: InkWell(onTap: onTap, child: content),
    );
  }

  Widget? _trailing() {
    if (row.warning != null) {
      return Row(
        mainAxisSize: MainAxisSize.min,
        children: <Widget>[
          const Icon(
            Icons.warning_amber_rounded,
            size: 14,
            color: AppColors.warningLight,
          ),
          const SizedBox(width: 5),
          Text(
            row.warning!,
            style: AppTypography.chip.copyWith(
              fontSize: 11.5,
              fontWeight: FontWeight.w700,
              color: AppColors.warningLight,
            ),
          ),
        ],
      );
    }
    if (row.tag != null) {
      final Color color = row.tagColor ?? AppColors.textMuted;
      if (row.isTagPlainText) {
        return Text(
          row.tag!,
          style: AppTypography.listValue.copyWith(
            fontSize: 12.5,
            fontWeight: FontWeight.w600,
            color: color,
          ),
        );
      }
      return Container(
        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
        decoration: BoxDecoration(
          color: AppColors.tint(color, 0.16),
          borderRadius: BorderRadius.circular(99),
        ),
        child: Text(
          row.tag!,
          style: AppTypography.badge.copyWith(
            fontSize: 10.5,
            letterSpacing: 0,
            color: color,
          ),
        ),
      );
    }
    switch (row._kind) {
      case _SettingsRowKind.toggle:
        return MeloraToggle(
          value: row.toggleValue ?? false,
          onChanged: row.onToggleChanged,
        );
      case _SettingsRowKind.value:
      case _SettingsRowKind.navigable:
        final String? value = row.value;
        if (value == null || value.isEmpty) {
          return null;
        }
        return Text(
          value,
          style: AppTypography.listValue.copyWith(fontSize: 12.5),
        );
      case _SettingsRowKind.label:
        return null;
    }
  }
}
