import '../../data/api/mixes_repository.dart'
    show MixKind, MixOrigin, MixSummary;
import '../../ui/strings/app_strings.dart';

/// Una fila de Home: su título y los mixes que cuelgan de ella.
class MixFamilyRow {
  const MixFamilyRow({required this.title, required this.mixes});

  final String title;
  final List<MixSummary> mixes;
}

class _MixFamily {
  const _MixFamily(this.title, this.kinds);

  final String title;
  final List<MixKind> kinds;
}

const List<MixKind> _madeForYouKinds = <MixKind>[
  MixKind.daily,
  MixKind.discovery,
  MixKind.deepCuts,
];

/// Orden fijo de las familias de Home (§7 de la especificación).
/// Un `get` y no una constante: el título depende del idioma activo.
List<_MixFamily> get _mixFamilies => <_MixFamily>[
  _MixFamily(AppStrings.homeMadeForYou, _madeForYouKinds),
  _MixFamily(AppStrings.homeArtistMixes, const <MixKind>[MixKind.artist]),
  _MixFamily(AppStrings.homeGenreMixes, const <MixKind>[MixKind.genre]),
  _MixFamily(AppStrings.homeRecommendedRadios, const <MixKind>[MixKind.radio]),
];

/// Los mixes que Home puede mostrar, en cualquier familia. Las radios pedidas
/// (`onDemand`) no salen en Home (§7) aunque el servidor no las mande.
/// Conserva el orden de la lista: el servidor ya la entrega por familia y, en
/// cada una, por `display_order` (que el cable no repite).
List<MixSummary> homeMixes(List<MixSummary> mixes) => <MixSummary>[
  for (final MixSummary mix in mixes)
    if (mix.origin == MixOrigin.system &&
        _mixFamilies.any(
          (_MixFamily family) => family.kinds.contains(mix.kind),
        ))
      mix,
];

/// Las filas de Home en el orden de §7, sin las familias vacías (D-323): ni
/// hueco ni encabezado.
List<MixFamilyRow> homeMixFamilyRows(List<MixSummary> mixes) {
  final List<MixSummary> visible = homeMixes(mixes);
  return <MixFamilyRow>[
    for (final _MixFamily family in _mixFamilies)
      if (visible.any((MixSummary mix) => family.kinds.contains(mix.kind)))
        MixFamilyRow(
          title: family.title,
          mixes: <MixSummary>[
            for (final MixSummary mix in visible)
              if (family.kinds.contains(mix.kind)) mix,
          ],
        ),
  ];
}
