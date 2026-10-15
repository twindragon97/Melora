from melora.interfaces.http.album_audio_substitution import substitute_audio_versions
from melora.providers.catalog import CandidateTrack

ATV = "MUSIC_VIDEO_TYPE_ATV"
OMV = "MUSIC_VIDEO_TYPE_OMV"


def _track(video_id: str, title: str, video_type: str, duration_s: int, album: str | None = None):
    return CandidateTrack(
        video_id=video_id,
        title=title,
        video_type=video_type,
        duration_s=duration_s,
        album_title=album,
        track_number=1,
    )


def test_videoclip_pasa_a_audio_con_su_duracion_y_conserva_el_resto():
    album = (_track("clip", "Song", OMV, 300, album="Disco"),)
    audio = (_track("aud", "Song", ATV, 240),)

    (result,) = substitute_audio_versions(album, audio)

    assert (result.video_id, result.video_type, result.duration_s) == ("aud", ATV, 240)
    assert result.album_title == "Disco"


def test_recuento_distinto_deja_el_album_intacto():
    album = (_track("clip", "Song", OMV, 300), _track("b", "Two", ATV, 100))
    audio = (_track("aud", "Song", ATV, 240),)

    assert substitute_audio_versions(album, audio) == album


def test_titulo_distinto_en_k_solo_deja_k_intacta():
    album = (_track("c1", "One", OMV, 300), _track("c2", "Two", OMV, 300))
    audio = (_track("a1", "Other", ATV, 200), _track("a2", "Two", ATV, 250))

    result = substitute_audio_versions(album, audio)

    assert result[0] == album[0]
    assert result[1].video_id == "a2"


def test_fila_atv_del_album_no_se_toca():
    album = (_track("x", "Song", ATV, 300),)
    audio = (_track("y", "Song", ATV, 240),)

    assert substitute_audio_versions(album, audio) == album


def test_audio_que_es_videoclip_en_k_deja_k_intacta():
    album = (_track("c1", "Song", OMV, 300),)
    audio = (_track("a1", "Song", OMV, 200),)

    assert substitute_audio_versions(album, audio) == album
