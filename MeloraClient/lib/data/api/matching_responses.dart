/// Las respuestas de las tres rutas de M12
/// (`interfaces/http/routes/matching.py`).
///
/// `D-33` y `D-110` punto 1: la confianza llega en **banda** —`high`, `medium`,
/// `low`— y el servidor no manda ningún porcentaje. El `score` y su desglose sí
/// viajan, porque la invariante 4 del contrato de matching pide que la decisión
/// sea reproducible desde lo guardado y porque las degradaciones solo se
/// entienden con ellos; lo que la pantalla enseña es la banda.
///
/// `degradations` es la lista de por qué un candidato no llega a banda Alta, ya
/// redactada por el servidor: "la duración no coincide con exactitud", "no es el
/// audio oficial, es un vídeo". Es lo que de verdad ayuda a elegir, y llega
/// hecho porque el motivo lo sabe quien tomó la decisión, no la pantalla.
library;

/// Banda de confianza. Cerrada a propósito: un valor desconocido del servidor
/// cae a [low], que es el lado seguro —se pregunta— y nunca a [high].
enum MatchBand {
  high,
  medium,
  low;

  static MatchBand fromWire(Object? value) => switch (value) {
    'high' => MatchBand.high,
    'medium' => MatchBand.medium,
    _ => MatchBand.low,
  };
}

/// Un candidato del expediente, ofrecido o descartado.
class MatchCandidateResponse {
  const MatchCandidateResponse({
    required this.videoId,
    required this.title,
    required this.artists,
    required this.albumTitle,
    required this.durationSeconds,
    required this.isOfficialAudio,
    required this.band,
    required this.degradations,
    required this.discardReason,
  });

  factory MatchCandidateResponse.fromJson(Map<String, dynamic> json) {
    return MatchCandidateResponse(
      videoId: json['video_id'] as String,
      title: json['title'] as String,
      artists: _stringList(json['artists']),
      albumTitle: json['album_title'] as String?,
      durationSeconds: json['duration_s'] as int?,
      isOfficialAudio: json['is_official_audio'] as bool?,
      band: MatchBand.fromWire(json['band']),
      degradations: _stringList(json['degradations']),
      discardReason: json['discard_reason'] as String?,
    );
  }

  final String videoId;
  final String title;
  final List<String> artists;
  final String? albumTitle;
  final int? durationSeconds;

  /// Tres estados, y el tercero importa: `null` es **«el proveedor no lo
  /// dijo»**, que no es lo mismo que «no es audio oficial».
  ///
  /// Antes era un `bool` y el servidor colapsaba su `video_type` —que es
  /// opcional— con un `==`, así que lo desconocido llegaba como `false` y la
  /// pantalla pintaba «Video» para una grabación de tipo desconocido (CR-3).
  /// El cliente no ve el identificador del proveedor (ADR-0002: ningún campo
  /// crudo cruza la frontera), solo lo que significa.
  final bool? isOfficialAudio;

  final MatchBand band;

  /// Por qué no llega a banda Alta, en texto ya redactado por el servidor.
  final List<String> degradations;

  /// Por qué se descartó, o `null` si es un candidato ofrecido.
  final String? discardReason;
}

/// El expediente entero.
class ResolutionResponse {
  const ResolutionResponse({
    required this.id,
    required this.trackId,
    required this.state,
    required this.targetTitle,
    required this.candidates,
    required this.discarded,
  });

  factory ResolutionResponse.fromJson(Map<String, dynamic> json) {
    final Map<String, dynamic> target =
        (json['target'] as Map<String, dynamic>?) ?? const <String, dynamic>{};
    return ResolutionResponse(
      id: json['id'] as String,
      trackId: json['track_id'] as String?,
      state: json['state'] as String,
      targetTitle: target['title'] as String? ?? '',
      candidates: _candidates(json['candidates']),
      discarded: _candidates(json['discarded']),
    );
  }

  final String id;
  final String? trackId;
  final String state;
  final String targetTitle;

  /// Los que sobrevivieron a los filtros, en el orden en que se decidió.
  final List<MatchCandidateResponse> candidates;

  /// Los rechazados, con su motivo. Llegan en su propia lista y no mezclados
  /// porque la pantalla los enseña en otro sitio —tras un desplegable,
  /// `D-110` punto 4—, y mezclarlos obligaría a filtrar para pintar.
  final List<MatchCandidateResponse> discarded;
}

/// Lo que devuelve pedir una identificación.
class ResolutionRequestResponse {
  const ResolutionRequestResponse({
    required this.id,
    required this.state,
    required this.needsYourPick,
    this.version,
  });

  factory ResolutionRequestResponse.fromJson(Map<String, dynamic> json) {
    return ResolutionRequestResponse(
      id: json['id'] as String?,
      state: json['state'] as String,
      needsYourPick: json['needs_your_pick'] as bool? ?? false,
      version: json['version'] is int ? json['version'] as int : null,
    );
  }

  /// `null` cuando la pista **ya tenia identidad** y no se abrio expediente
  /// nuevo: hoy no se decidio nada, asi que no hay nada que leer.
  ///
  /// Era `String` a secas y el `as String` reventaba con el `null`, lo que
  /// salia como "Melora couldn't identify this track right now" para una
  /// cancion perfectamente identificada. Lo encontro el owner probando la app,
  /// y lo causo el arreglo del hallazgo F1: cambie el contrato del servidor y
  /// no mire quien lo consumia. Misma junta entre capas que S5.
  final String? id;

  final String state;

  /// `true` cuando hay que preguntar. Lo manda el servidor ya resuelto en vez
  /// de dejar que el cliente compare `state` con una cadena: la lista de
  /// estados crece, y la pregunta "¿hay que preguntar?" tiene que tener una
  /// respuesta, no una por sitio donde se compare.
  final bool needsYourPick;

  /// `version` de la raíz (M19): la del estado de descargas tras la acción.
  final int? version;
}

/// Lo que devuelve elegir.
class ChoiceResponse {
  const ChoiceResponse({
    required this.state,
    required this.identityConfirmed,
    this.version,
  });

  factory ChoiceResponse.fromJson(Map<String, dynamic> json) {
    return ChoiceResponse(
      state: json['state'] as String,
      identityConfirmed: json['identity_confirmed'] as bool? ?? false,
      version: json['version'] is int ? json['version'] as int : null,
    );
  }

  final String state;

  /// `false` cuando se marcó "ninguna de éstas": no se afirmó ninguna
  /// identidad, que es justo lo que el usuario estaba diciendo.
  final bool identityConfirmed;

  /// `version` de la raíz (M19); `null` si el servidor no la manda.
  final int? version;
}

List<String> _stringList(Object? value) {
  if (value is! List) {
    return const <String>[];
  }
  return <String>[
    for (final Object? item in value)
      if (item is String) item,
  ];
}

List<MatchCandidateResponse> _candidates(Object? value) {
  if (value is! List) {
    return const <MatchCandidateResponse>[];
  }
  return <MatchCandidateResponse>[
    for (final Object? item in value)
      if (item is Map<String, dynamic>) MatchCandidateResponse.fromJson(item),
  ];
}
