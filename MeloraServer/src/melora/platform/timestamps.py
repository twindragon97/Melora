"""Formato de fecha del contrato HTTP, único para todas las rutas."""

from __future__ import annotations

from datetime import UTC, datetime


def format_contract_timestamp(value: datetime) -> str:
    """UTC con microsegundos y `Z` (`2026-10-17T09:00:00.000000Z`).

    Una fecha sin zona se interpreta como hora local del proceso (`astimezone`);
    las columnas `timestamptz` llegan siempre con zona.
    """
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
