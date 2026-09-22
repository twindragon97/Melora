import 'package:flutter/material.dart';

import '../app/theme/app_colors.dart';
import '../app/theme/app_typography.dart';
import 'strings/app_strings.dart';
import 'track_table_row.dart'
    show TrackTableLayout, trackTableActionWidth, trackTableShowsAlbum;

/// Cabecera de columnas de `TrackTableRow` (D:L444-446): textos en mayúsculas
/// de 10,5 px y una línea tenue debajo.
///
/// Sus anchos coinciden con los de `TrackTableRow` para que las filas queden
/// alineadas. [showCancelColumn] reserva el hueco de la columna ✕ solo cuando
/// la lista de abajo la usa (pantalla de descargas).
class TrackTableHeader extends StatelessWidget {
  const TrackTableHeader({
    this.layout = TrackTableLayout.full,
    this.showCancelColumn = false,
    super.key,
  });

  final TrackTableLayout layout;
  final bool showCancelColumn;

  @override
  Widget build(BuildContext context) {
    return LayoutBuilder(
      builder: (BuildContext context, BoxConstraints constraints) =>
          _build(trackTableShowsAlbum(layout, constraints.maxWidth)),
    );
  }

  Widget _build(bool showAlbum) {
    final bool compact = layout == TrackTableLayout.compact;
    final SizedBox gap = SizedBox(width: compact ? 10 : 14);

    return Container(
      padding: EdgeInsets.fromLTRB(compact ? 8 : 12, 0, compact ? 8 : 12, 8),
      decoration: const BoxDecoration(
        border: Border(bottom: BorderSide(color: Color(0x0FFFFFFF))),
      ),
      child: Row(
        children: <Widget>[
          SizedBox(
            width: compact ? 26 : 34,
            child: _label(AppStrings.trackTableColumnIndex, TextAlign.right),
          ),
          gap,
          Expanded(child: _label(AppStrings.trackTableColumnTitle)),
          if (showAlbum) ...<Widget>[
            gap,
            SizedBox(
              width: 190,
              child: _label(AppStrings.trackTableColumnAlbum),
            ),
          ],
          gap,
          SizedBox(
            width: compact ? 116 : 170,
            child: _label(AppStrings.trackTableColumnState),
          ),
          gap,
          SizedBox(
            width: compact ? 48 : 60,
            child: _label(AppStrings.trackTableColumnDuration, TextAlign.right),
          ),
          gap,
          SizedBox(width: trackTableActionWidth(layout)),
          if (showCancelColumn) ...<Widget>[gap, const SizedBox(width: 30)],
        ],
      ),
    );
  }

  Widget _label(String text, [TextAlign align = TextAlign.left]) => Text(
    text.toUpperCase(),
    textAlign: align,
    style: AppTypography.fieldLabel.copyWith(
      fontSize: 10.5,
      letterSpacing: 1.2,
      color: AppColors.textMuted,
    ),
  );
}
