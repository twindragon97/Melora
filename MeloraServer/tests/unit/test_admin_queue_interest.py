"""M24c-1b S2b-1: registro de interés de admin en la cola (spec m24c-downloads §1.5/§1.6)."""

from __future__ import annotations

import uuid

from melora.realtime.admin_queue_interest import ADMIN_QUEUE_INTEREST_TTL_SECONDS, AdminQueueInterest
from melora.realtime.hub import HubRegistry
from melora.realtime.listener import AccountEvent

ADMIN = uuid.UUID(int=1)
OTHER_ADMIN = uuid.UUID(int=2)
SESSION_A = uuid.UUID(int=11)
SESSION_B = uuid.UUID(int=12)
OTHER_SESSION = uuid.UUID(int=13)


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_the_ttl_is_ninety_seconds() -> None:
    assert ADMIN_QUEUE_INTEREST_TTL_SECONDS == 90.0


def test_an_interest_is_alive_at_89_seconds_and_gone_at_91() -> None:
    clock = _Clock()
    interest = AdminQueueInterest(clock=clock)
    interest.register(SESSION_A, ADMIN)

    clock.now += 89
    assert interest.sessions() == {SESSION_A: ADMIN}

    clock.now += 2
    assert interest.sessions() == {}


def test_registering_again_renews_the_expiry() -> None:
    clock = _Clock()
    interest = AdminQueueInterest(clock=clock)
    interest.register(SESSION_A, ADMIN)

    clock.now += 60
    interest.register(SESSION_A, ADMIN)
    clock.now += 60  # 120 s desde la primera anotación, 60 desde la renovación

    assert interest.sessions() == {SESSION_A: ADMIN}


def test_expired_sessions_are_pruned_and_live_ones_kept() -> None:
    clock = _Clock()
    interest = AdminQueueInterest(clock=clock)
    interest.register(SESSION_A, ADMIN)
    clock.now += 60
    interest.register(SESSION_B, OTHER_ADMIN)
    clock.now += 40

    assert interest.sessions() == {SESSION_B: OTHER_ADMIN}


def test_forget_user_removes_only_that_users_sessions() -> None:
    interest = AdminQueueInterest()
    interest.register(SESSION_A, ADMIN)
    interest.register(SESSION_B, ADMIN)
    interest.register(OTHER_SESSION, OTHER_ADMIN)

    interest.forget_user(ADMIN)

    assert interest.sessions() == {OTHER_SESSION: OTHER_ADMIN}


def test_forget_session_removes_only_that_session_and_tolerates_unknown_ones() -> None:
    interest = AdminQueueInterest()
    interest.register(SESSION_A, ADMIN)
    interest.register(SESSION_B, ADMIN)

    interest.forget_session(SESSION_A)
    interest.forget_session(OTHER_SESSION)

    assert interest.sessions() == {SESSION_B: ADMIN}


def _registry_with_interest() -> tuple[HubRegistry, AdminQueueInterest]:
    interest = AdminQueueInterest()
    interest.register(SESSION_A, ADMIN)
    interest.register(OTHER_SESSION, OTHER_ADMIN)
    # `reader` no se usa: no se abre ningún stream, que es justo el caso.
    return HubRegistry(reader=None, admin_queue_interest=interest), interest  # type: ignore[arg-type]


def test_permissions_changed_without_a_hub_in_this_process_forgets_the_interest() -> None:
    hubs, interest = _registry_with_interest()
    assert hubs.hub_of(ADMIN) is None

    hubs.notify_account_event(AccountEvent(ADMIN, "account.permissions_changed", permissions_version=4))

    assert interest.sessions() == {OTHER_SESSION: OTHER_ADMIN}


def test_status_changed_without_a_hub_forgets_the_interest() -> None:
    hubs, interest = _registry_with_interest()

    hubs.notify_account_event(AccountEvent(ADMIN, "account.status_changed"))

    assert interest.sessions() == {OTHER_SESSION: OTHER_ADMIN}


def test_a_session_revoked_event_forgets_only_that_session_even_without_a_hub() -> None:
    hubs, interest = _registry_with_interest()
    interest.register(SESSION_B, ADMIN)
    assert hubs.hub_of(ADMIN) is None

    hubs.notify_account_event(
        AccountEvent(ADMIN, "session.revoked", session_id=SESSION_A, reason_code="user_revoked")
    )

    assert interest.sessions() == {SESSION_B: ADMIN, OTHER_SESSION: OTHER_ADMIN}


def test_clear_removes_every_session() -> None:
    interest = AdminQueueInterest()
    interest.register(SESSION_A, ADMIN)
    interest.register(OTHER_SESSION, OTHER_ADMIN)

    interest.clear()

    assert interest.sessions() == {}


def test_an_interest_is_gone_at_exactly_90_seconds() -> None:
    clock = _Clock()
    interest = AdminQueueInterest(clock=clock)
    interest.register(SESSION_A, ADMIN)

    clock.now += 90.0

    assert interest.sessions() == {}
