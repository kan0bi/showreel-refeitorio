"""Datas, horas, feriados e a regra do prazo (sempre no fuso de Lisboa).

Só há almoços de segunda a sexta-feira, exceto feriados (nacionais + os que a Administração acrescentar).
O prazo para pedir é às 15h00 (configurável) do dia útil anterior ao almoço.
"""
from __future__ import annotations

import json
import threading
import time as _time
from datetime import date, datetime, time, timedelta
from functools import lru_cache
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


# =========================================================================== feriados

def easter(year: int) -> date:
    """Domingo de Páscoa (calendário gregoriano)."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    return date(year, month, day)


@lru_cache(maxsize=64)
def national_holidays(year: int) -> dict[date, str]:
    """Feriados nacionais obrigatórios em Portugal."""
    e = easter(year)
    return {
        date(year, 1, 1): "Ano Novo",
        e - timedelta(days=2): "Sexta-feira Santa",
        e: "Páscoa",
        date(year, 4, 25): "Dia da Liberdade",
        date(year, 5, 1): "Dia do Trabalhador",
        e + timedelta(days=60): "Corpo de Deus",
        date(year, 6, 10): "Dia de Portugal",
        date(year, 8, 15): "Assunção de Nossa Senhora",
        date(year, 10, 5): "Implantação da República",
        date(year, 11, 1): "Dia de Todos-os-Santos",
        date(year, 12, 1): "Restauração da Independência",
        date(year, 12, 8): "Imaculada Conceição",
        date(year, 12, 25): "Natal",
    }


# Feriados acrescentados na Administração (municipal, Carnaval, pontes…), guardados na tabela settings.
#   extra_holidays  = JSON [{"date": "2026-06-13", "name": "Santo António"} | {"date": "06-13", ...}]
#                     "MM-DD" repete todos os anos; "AAAA-MM-DD" é só nesse dia
#   holiday_carnaval = "1" para não haver almoço na terça-feira de Carnaval
_extra_cache: dict = {"at": 0.0, "items": [], "carnaval": False, "gen": 0}
_extra_lock = threading.Lock()


def invalidate_holidays(items: list[dict] | None = None, carnaval: bool | None = None) -> None:
    """Chamado depois de a Administração gravar feriados. Com os valores novos, atualiza logo a memória
    (não depende de voltar a ler a base de dados); sem eles, obriga a ler de novo.
    Nova «geração»: uma leitura que já estava a decorrer nunca repõe os valores antigos."""
    with _extra_lock:
        _extra_cache["gen"] += 1
        if items is not None and carnaval is not None:
            _extra_cache.update(at=_time.monotonic(), items=list(items), carnaval=carnaval)
        else:
            _extra_cache["at"] = 0.0


def _extras() -> tuple[list[dict], bool]:
    if _time.monotonic() - _extra_cache["at"] > 30:
        gen = _extra_cache["gen"]
        items, carnaval = [], False
        try:
            from . import db
            with db.session() as conn:
                rows = {r["key"]: r["value"] for r in conn.execute(
                    "SELECT key, value FROM settings WHERE key IN ('extra_holidays','holiday_carnaval')").fetchall()}
        except Exception:
            # base de dados ocupada ou ainda não criada: usa o que já estava em memória e tenta de novo na próxima vez
            # (nunca guardar uma lista vazia por engano — os feriados acrescentados «desapareciam» durante 30 s)
            return _extra_cache["items"], _extra_cache["carnaval"]
        try:
            items = json.loads(rows.get("extra_holidays") or "[]")
        except ValueError:
            items = []
        carnaval = rows.get("holiday_carnaval") == "1"
        with _extra_lock:
            if gen != _extra_cache["gen"]:
                return items, carnaval  # entretanto houve alterações: usa o que leu, sem guardar em memória
            _extra_cache.update(at=_time.monotonic(), items=items, carnaval=carnaval)
    return _extra_cache["items"], _extra_cache["carnaval"]


def holidays(year: int) -> dict[date, str]:
    result = dict(national_holidays(year))
    items, carnaval = _extras()
    if carnaval:
        result.setdefault(easter(year) - timedelta(days=47), "Carnaval")
    for item in items:
        raw, name = str(item.get("date", "")), str(item.get("name") or "Feriado")
        try:
            d = date.fromisoformat(f"{year}-{raw}") if len(raw) == 5 else date.fromisoformat(raw)
        except ValueError:
            continue
        if d.year == year:
            result.setdefault(d, name)
    return result


def holiday_name(d: date) -> str:
    return holidays(d.year).get(d, "")


def is_meal_day(d: date) -> bool:
    """Há almoço neste dia? (segunda a sexta-feira e não feriado)"""
    return d.weekday() < 5 and not holiday_name(d)


def no_meal_reason(d: date) -> str:
    """Texto a explicar porque não há almoço (vazio se houver)."""
    if d.weekday() == 5:
        return "Ao sábado não há almoços."
    if d.weekday() == 6:
        return "Ao domingo não há almoços."
    name = holiday_name(d)
    return f"Dia {d.day} de {MONTHS[d.month - 1]} é feriado ({name}): não há almoços." if name else ""


def next_meal_day(after: date | None = None) -> date:
    d = (after or today()) + timedelta(days=1)
    for _ in range(40):
        if is_meal_day(d):
            return d
        d += timedelta(days=1)
    return d


# =========================================================================== prazo dos pedidos

def deadline_for(meal_date: date) -> datetime:
    """Prazo: 15h00 (configurável) do dia útil anterior à refeição — salta fins de semana e feriados.
    Ex.: almoço de terça → segunda às 15h00; almoço de segunda → sexta às 15h00."""
    previous = meal_date - timedelta(days=1)
    if config.DEADLINE_WEEKDAYS_ONLY:
        for _ in range(40):
            if is_meal_day(previous):
                break
            previous -= timedelta(days=1)
    return datetime.combine(previous, time(config.ORDER_DEADLINE_HOUR, config.ORDER_DEADLINE_MINUTE), tzinfo=TZ)


def orders_open(meal_date: date, at: datetime | None = None) -> bool:
    return is_meal_day(meal_date) and (at or now()) < deadline_for(meal_date)


def same_day_guests_until(meal_date: date) -> datetime:
    """Hora limite dos convites feitos no próprio dia (ex.: 14h30 desse dia)."""
    return datetime.combine(meal_date, time(config.SAME_DAY_GUESTS_HOUR, config.SAME_DAY_GUESTS_MINUTE), tzinfo=TZ)


def same_day_guests_open(meal_date: date, at: datetime | None = None) -> bool:
    """Hoje, num dia com almoço, até à hora limite: ainda se podem convidar pessoas «Sem escolha»."""
    at = at or now()
    return meal_date == at.date() and is_meal_day(meal_date) and at < same_day_guests_until(meal_date)


def dinner_guests_open(meal_date: date, at: datetime | None = None) -> bool:
    """Jantares de convidados: num dia útil (sem feriado), até à hora limite do próprio dia (14h30)."""
    at = at or now()
    limit = datetime.combine(meal_date, time(config.DINNER_GUESTS_HOUR, config.DINNER_GUESTS_MINUTE), tzinfo=TZ)
    return is_meal_day(meal_date) and at < limit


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
