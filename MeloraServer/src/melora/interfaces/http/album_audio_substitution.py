"""Sustitución de videoclips de un álbum por sus versiones de audio (ADR-0021 §1).

Vive junto a `external_track_filter` porque se aplicará en el mismo punto: el
contenido del álbum que ve el cliente. Es pura y no conoce al proveedor.
"""

from __future__ import annotations

from dataclasses import replace

from melora.catalog.normalization import normalize_v1
from melora.providers.catalog import OFFICIAL_AUDIO_VIDEO_TYPE, CandidateTrack

_MUSIC_VIDEO_TYPE = "MUSIC_VIDEO_TYPE_OMV"


def substitute_audio_versions(
    album_tracks: tuple[CandidateTrack, ...],
    audio_tracks: tuple[CandidateTrack, ...],
) -> tuple[CandidateTrack, ...]:
    """Cambia, posición a posición, un videoclip por su pista de audio.

    Solo se sustituye con certeza: mismo recuento en ambas listas, y en la
    posición *k* un videoclip en el álbum, audio oficial en la lista de audio y
    el mismo título normalizado. Se toman `video_id`, `video_type` y
    `duration_s` del audio; el resto de campos sigue siendo el del álbum. Si el
    recuento difiere, el orden no es de fiar y nada se toca.
    """
    if len(album_tracks) != len(audio_tracks):
        return album_tracks
    return tuple(
        _audio_version_or_same(album_track, audio_track)
        for album_track, audio_track in zip(album_tracks, audio_tracks, strict=True)
    )


def _audio_version_or_same(album_track: CandidateTrack, audio_track: CandidateTrack) -> CandidateTrack:
    if album_track.video_type != _MUSIC_VIDEO_TYPE:
        return album_track
    if audio_track.video_type != OFFICIAL_AUDIO_VIDEO_TYPE:
        return album_track
    if normalize_v1(album_track.title) != normalize_v1(audio_track.title):
        return album_track
    return replace(
        album_track,
        video_id=audio_track.video_id,
        video_type=audio_track.video_type,
        duration_s=audio_track.duration_s,
    )
