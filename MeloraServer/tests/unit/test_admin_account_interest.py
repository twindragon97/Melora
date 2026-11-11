"""M24c-4 S5b: registro de interés de admin en una cuenta de la cola."""

from __future__ import annotations

import uuid

from melora.realtime.admin_account_interest import AdminAccountInterest
from melora.realtime.hub import HubRegistry
from melora.realtime.listener import AccountEvent

ADMIN_A = uuid.UUID(int=1)
ADMIN_B = uuid.UUID(int=2)
SESSION_A = uuid.UUID(int=11)
SESSION_B = uuid.UUID(int=12)
ACCOUNT_X = uuid.UUID(int=21)
ACCOUNT_Y = uuid.UUID(int=22)


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _interest(clock: _Clock | None = None) -> AdminAccountInterest:
    return AdminAccountInterest(clock=clock or _Clock(), ttl_seconds=90.0)


def test_sessions_for_returns_only_those_watching_that_account() -> None:
    interest = _interest()
    interest.register(SESSION_A, ADMIN_A, ACCOUNT_X)
    interest.register(SESSION_B, ADMIN_B, ACCOUNT_Y)

    assert interest.sessions_for(ACCOUNT_X) == {SESSION_A: ADMIN_A}
    assert interest.sessions_for(ACCOUNT_Y) == {SESSION_B: ADMIN_B}


def test_registering_another_account_replaces_the_previous_one() -> None:
    interest = _interest()
    interest.register(SESSION_A, ADMIN_A, ACCOUNT_X)

    interest.register(SESSION_A, ADMIN_A, ACCOUNT_Y)

    assert interest.sessions_for(ACCOUNT_X) == {}
    assert interest.sessions_for(ACCOUNT_Y) == {SESSION_A: ADMIN_A}


def test_registration_expires_after_the_ttl() -> None:
    clock = _Clock()
    interest = _interest(clock)
    interest.register(SESSION_A, ADMIN_A, ACCOUNT_X)

    clock.now += 89.0
    assert interest.sessions_for(ACCOUNT_X) == {SESSION_A: ADMIN_A}
    clock.now += 1.0
    assert interest.sessions_for(ACCOUNT_X) == {}


def test_registering_again_renews_the_ttl() -> None:
    clock = _Clock()
    interest = _interest(clock)
    interest.register(SESSION_A, ADMIN_A, ACCOUNT_X)
    clock.now += 60.0
    interest.register(SESSION_A, ADMIN_A, ACCOUNT_X)

    clock.now += 60.0

    assert interest.sessions_for(ACCOUNT_X) == {SESSION_A: ADMIN_A}


def test_forget_user_drops_the_actors_sessions_not_the_watched_accounts() -> None:
    interest = _interest()
    interest.register(SESSION_A, ADMIN_A, ACCOUNT_X)
    interest.register(SESSION_B, ADMIN_B, ACCOUNT_X)

    interest.forget_user(ADMIN_A)

    assert interest.sessions_for(ACCOUNT_X) == {SESSION_B: ADMIN_B}


def test_forgetting_the_watched_account_as_a_user_does_not_drop_its_watchers() -> None:
    interest = _interest()
    interest.register(SESSION_A, ADMIN_A, ACCOUNT_X)

    interest.forget_user(ACCOUNT_X)

    assert interest.sessions_for(ACCOUNT_X) == {SESSION_A: ADMIN_A}


def _registry_with_interest() -> tuple[HubRegistry, AdminAccountInterest]:
    interest = _interest()
    interest.register(SESSION_A, ADMIN_A, ACCOUNT_X)
    interest.register(SESSION_B, ADMIN_B, ACCOUNT_X)
    # Sin lector ni streams: es el caso del admin con interés y sin hub en este proceso.
    return HubRegistry(reader=None, admin_account_interest=interest), interest  # type: ignore[arg-type]


def test_permissions_and_status_changes_forget_the_actors_interest_without_a_hub() -> None:
    for event_type in ("account.permissions_changed", "account.status_changed"):
        hubs, interest = _registry_with_interest()

        hubs.notify_account_event(AccountEvent(ADMIN_A, event_type))

        assert interest.sessions_for(ACCOUNT_X) == {SESSION_B: ADMIN_B}


def test_session_revoked_forgets_only_that_session() -> None:
    hubs, interest = _registry_with_interest()

    hubs.notify_account_event(
        AccountEvent(ADMIN_A, "session.revoked", session_id=SESSION_A, reason_code="user_revoked")
    )

    assert interest.sessions_for(ACCOUNT_X) == {SESSION_B: ADMIN_B}


async def test_shutdown_clears_the_interest() -> None:
    hubs, interest = _registry_with_interest()

    await hubs.shutdown()

    assert interest.sessions_for(ACCOUNT_X) == {}


def test_forget_session_if_drops_the_session_watching_that_account() -> None:
    interest = _interest()
    witness = interest.register(SESSION_A, ADMIN_A, ACCOUNT_X)

    interest.forget_session_if(SESSION_A, witness)

    assert interest.sessions_for(ACCOUNT_X) == {}


def test_forget_session_if_keeps_a_session_that_moved_to_another_account() -> None:
    interest = _interest()
    stale = interest.register(SESSION_A, ADMIN_A, ACCOUNT_X)
    interest.register(SESSION_A, ADMIN_A, ACCOUNT_Y)

    interest.forget_session_if(SESSION_A, stale)

    assert interest.sessions_for(ACCOUNT_Y) == {SESSION_A: ADMIN_A}


def test_forget_session_if_keeps_a_newer_note_of_the_same_account() -> None:
    interest = _interest()
    first = interest.register(SESSION_A, ADMIN_A, ACCOUNT_X)
    second = interest.register(SESSION_A, ADMIN_A, ACCOUNT_X)

    interest.forget_session_if(SESSION_A, first)
    assert interest.sessions_for(ACCOUNT_X) == {SESSION_A: ADMIN_A}

    interest.forget_session_if(SESSION_A, second)
    assert interest.sessions_for(ACCOUNT_X) == {}


def test_clear_also_drops_the_witnesses() -> None:
    interest = _interest()
    interest.register(SESSION_A, ADMIN_A, ACCOUNT_X)

    interest.clear()

    assert interest.noted_generation(SESSION_A) is None
    assert interest._witness_of == {}


def test_forget_session_if_does_not_touch_other_sessions_or_unknown_ones() -> None:
    interest = _interest()
    witness = interest.register(SESSION_A, ADMIN_A, ACCOUNT_X)
    other = interest.register(SESSION_B, ADMIN_B, ACCOUNT_X)

    interest.forget_session_if(SESSION_A, witness)
    interest.forget_session_if(uuid.UUID(int=999), other)

    assert interest.sessions_for(ACCOUNT_X) == {SESSION_B: ADMIN_B}


def test_forget_session_and_clear() -> None:
    interest = _interest()
    interest.register(SESSION_A, ADMIN_A, ACCOUNT_X)
    interest.register(SESSION_B, ADMIN_B, ACCOUNT_X)

    interest.forget_session(SESSION_A)
    interest.forget_session(uuid.UUID(int=999))
    assert interest.sessions_for(ACCOUNT_X) == {SESSION_B: ADMIN_B}

    interest.clear()
    assert interest.sessions_for(ACCOUNT_X) == {}
