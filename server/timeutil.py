"""Datas, horas e a regra do prazo das 18h00 (sempre no fuso de Lisboa)."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from . import config

TZ = ZoneInfo(config.TIMEZONE)

WEEKDAYS = ["segunda-feira", "terça-feira", "quarta-feira", "quinta-feira",
            "sexta-feira", "sábado", "domingo"]
MONTHS = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho",
          "agosto", "setembro", "outubro", "novembro", "dezembro"]


def now() -> datetime:
    return datetime.now(TZ)


def today() -> date:
    return now().date()


def parse_date(value: str) -> date:
    return date.fromisoformat(value)


def deadline_for(meal_date: date) -> datetime:
    """Prazo: 14h30 (configurável) do dia útil anterior à refeição.
    Ex.: almoço de terça → segunda às 14h30; almoço de segunda (ou sábado/domingo) → sexta às 14h30."""
    previous = meal_date - timedelta(days=1)
    if config.DEADLINE_WEEKDAYS_ONLY:
        while previous.weekday() >= 5:  # 5 = sábado, 6 = domingo
            previous -= timedelta(days=1)
    return datetime.combine(previous, time(config.ORDER_DEADLINE_HOUR, config.ORDER_DEADLINE_MINUTE), tzinfo=TZ)


def orders_open(meal_date: date, at: datetime | None = None) -> bool:
    return (at or now()) < deadline_for(meal_date)


def iso_now() -> str:
    return now().isoformat(timespec="seconds")


def long_date(d: date) -> str:
    """Ex.: 'quinta-feira, 3 de dezembro de 2026'."""
    return f"{WEEKDAYS[d.weekday()]}, {d.day} de {MONTHS[d.month - 1]} de {d.year}"


def short_date(d: date) -> str:
    return d.strftime("%d/%m/%Y")


def fmt_datetime(value: str | None) -> str:
    if not value:
        return ""
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TZ)
    return dt.astimezone(TZ).strftime("%d/%m/%Y %H:%M:%S")


def fmt_time(value: str | None) -> str:
    if not value:
        return ""
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TZ)
    return dt.astimezone(TZ).strftime("%H:%M")
