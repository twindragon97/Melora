"""`PostgresProfileStore` contra PostgreSQL real. Rol del worker; el propietario siembra."""

from __future__ import annotations

from sqlalchemy import event

from melora.catalog.normalization import normalize_title
from melora.personalization.profile_store import PostgresProfileStore
from tests.integration.test_readiness_evaluator import E, e  # noqa: F401  (fixture `e`)


def tk(e: E, artist: str, title: str) -> tuple[str, str]:
    return e.key(artist), normalize_title(title)


async def test_seeds_known_and_familiarity(e: E) -> None:
    g = await e.user()
    big, small, liker = e.key("Big"), e.key("Small"), e.key("Liker")
    await e.put_signals(
        g,
        [
            ("top_artist", "overall", big, "", 500),
            ("top_artist", "overall", small, "", 50),
            ("top_track", "overall", big, "cancion a", 40),
            ("top_track", "1month", big, "cancion a", 90),
            ("loved", "", small, "cancion b", None),
            ("recent_track", "", big, "cancion c", None),  # la clave primaria impide repetirla: cuenta 1
        ],
    )
    liked_artist = await e.artist(e.name("Liker"))
    liked_track = await e.track(liked_artist, "Cancion D")
    await e.like(g, liked_track)

    profile = await PostgresProfileStore(e.worker).load_profile(g.user_id)

    order = [seed.artist_key for seed in profile.seeds]
    assert order.index(big) < order.index(small)
    assert liker in order
    assert profile.known_tracks == {
        (big, "cancion a"),
        (small, "cancion b"),
        (big, "cancion c"),
        (liker, normalize_title("Cancion D")),
    }
    assert profile.familiarity(big, "cancion a") == 90  # el máximo de top_track, no la suma
    assert profile.familiarity(big, "cancion c") == 1
    assert profile.familiarity(small, "cancion b") == 0


async def test_listen_counts_only_with_switch_on(e: E) -> None:
    g = await e.user()
    artist = await e.artist(e.name("Local"))
    track = await e.track(artist, "Solo Local")
    await e.listens(g, track, 3)
    key = tk(e, "Local", "Solo Local")
    store = PostgresProfileStore(e.worker)

    await e.x("INSERT INTO personalization_settings (user_id, use_listening_history) VALUES (:u, true)", u=g.user_id)
    on = await store.load_profile(g.user_id)
    assert key in on.known_tracks and on.familiarity(*key) == 3
    assert [seed.artist_key for seed in on.seeds] == [key[0]]
    assert on.seeds[0].can_expand is True

    await e.x("UPDATE personalization_settings SET use_listening_history = false WHERE user_id = :u", u=g.user_id)
    statements: list[str] = []

    def record(_connection, _cursor, statement, *_rest) -> None:
        statements.append(statement)

    # `build_profile` ya ignora `listen` con el interruptor apagado, así que el resultado no delata una
    # lectura de más: se comprueba que la consulta ni se ejecuta.
    event.listen(e.worker.sync_engine, "before_cursor_execute", record)
    try:
        off = await store.load_profile(g.user_id)
    finally:
        event.remove(e.worker.sync_engine, "before_cursor_execute", record)
    assert statements and not any("FROM listen" in statement for statement in statements)
    assert off.known_tracks == frozenset()
    assert off.seeds == ()


async def _listener_of(e: E, label: str) -> tuple[object, str]:
    """Usuario sin señales de Last.fm que sólo tiene escuchas locales de un artista; devuelve (usuario, clave)."""
    g = await e.user()
    artist = await e.artist(e.name(label).lower())
    await e.listens(g, await e.track(artist, "Pista"), 3)
    return g, e.key(label)


async def _graph_artist(e: E, provider: str, key: str, name: str) -> None:
    e.cache_keys.append(key)
    await e.x(
        "INSERT INTO graph_artist (provider, artist_key, artist_name, normalizer_version) VALUES (:p, :k, :n, 1)",
        p=provider,
        k=key,
        n=name,
    )


async def _seed_name(e: E, user) -> str:
    profile = await PostgresProfileStore(e.worker).load_profile(user.user_id)
    assert len(profile.seeds) == 1
    return profile.seeds[0].name


async def test_name_comes_from_lastfm_cache_without_signals(e: E) -> None:
    g, key = await _listener_of(e, "Gloryhammer")
    await _graph_artist(e, "listenbrainz", key, e.name("Gloryhammer from LB"))
    await _graph_artist(e, "lastfm", key, e.name("Gloryhammer"))

    assert await _seed_name(e, g) == e.name("Gloryhammer")


async def test_listenbrainz_name_equal_to_key_is_ignored_in_favour_of_similar_name(e: E) -> None:
    g, key = await _listener_of(e, "Gloryhammer")
    other = e.key("Otro")
    await _graph_artist(e, "listenbrainz", key, key)
    await _graph_artist(e, "listenbrainz", other, e.name("Otro"))
    await e.x(
        "INSERT INTO graph_similar_artist (provider, artist_key, similar_key, similar_name, match) "
        "VALUES ('listenbrainz', :o, :k, :n, 0.5)",
        o=other,
        k=key,
        n=e.name("Gloryhammer"),
    )

    assert await _seed_name(e, g) == e.name("Gloryhammer")


async def test_listenbrainz_real_name_beats_similar_name(e: E) -> None:
    g, key = await _listener_of(e, "Gloryhammer")
    other = e.key("Otro")
    await _graph_artist(e, "listenbrainz", key, e.name("Nombre LB"))
    await _graph_artist(e, "listenbrainz", other, e.name("Otro"))
    await e.x(
        "INSERT INTO graph_similar_artist (provider, artist_key, similar_key, similar_name, match) "
        "VALUES ('listenbrainz', :o, :k, 'Similar Name', 0.5)",
        o=other,
        k=key,
    )

    assert await _seed_name(e, g) == e.name("Nombre LB")


async def test_name_falls_back_to_key_without_any_source(e: E) -> None:
    g, key = await _listener_of(e, "Gloryhammer")

    assert await _seed_name(e, g) == key


async def test_signal_name_wins_over_graph_names(e: E) -> None:
    g = await e.user()
    key = e.key("Gloryhammer")
    await e.put_signals(g, [("top_artist", "overall", key, "", 100)])
    await e.x(
        "UPDATE personalization_signal SET artist_name = :n WHERE user_id = :u AND artist_key = :k",
        n=e.name("Desde Señal"),
        u=g.user_id,
        k=key,
    )
    await _graph_artist(e, "lastfm", key, e.name("Desde Cache"))

    assert await _seed_name(e, g) == e.name("Desde Señal")


async def test_two_users_do_not_mix(e: E) -> None:
    first, second = await e.user(), await e.user()
    mine, theirs = e.key("Mine"), e.key("Theirs")
    await e.put_signals(first, [("top_artist", "overall", mine, "", 100), ("top_track", "overall", mine, "uno", 5)])
    await e.put_signals(second, [("top_artist", "overall", theirs, "", 100), ("top_track", "overall", theirs, "dos", 7)])

    profile = await PostgresProfileStore(e.worker).load_profile(first.user_id)

    assert [seed.artist_key for seed in profile.seeds] == [mine]
    assert profile.known_tracks == {(mine, "uno")}
