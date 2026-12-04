"""Teste de concorrência dos feriados: python tests/holidays_test.py

Várias tarefas consultam os feriados sem parar (como o agendador e os pedidos da app) enquanto a
Administração acrescenta e remove um feriado. Depois de cada alteração, a consulta seguinte tem de
ver logo o estado novo — nunca o antigo.
"""
from __future__ import annotations

import os
import sys
import tempfile
import threading
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.update({"DATA_DIR": tempfile.mkdtemp(prefix="refeitorio-feriados-"), "SECRET_KEY": "teste"})

from server import app as _app  # noqa: E402,F401  (carrega os módulos pela ordem normal)
from server import db, sysadmin, timeutil  # noqa: E402


def main():
    db.init()
    day = date(2031, 6, 18)  # quarta-feira, dia útil normal
    assert timeutil.is_meal_day(day)
    stop = threading.Event()
    errors: list[str] = []

    def reader():
        import time
        while not stop.is_set():
            time.sleep(0.001)
            try:
                timeutil.is_meal_day(day)
                timeutil.next_meal_day(date(2031, 6, 16))
            except Exception as exc:  # pragma: no cover
                errors.append(repr(exc))

    threads = [threading.Thread(target=reader, daemon=True) for _ in range(3)]
    for t in threads:
        t.start()
    wrong = 0
    try:
        for i in range(40):
            sysadmin.add_holiday(sysadmin.HolidayIn(date=day.isoformat(), name="Feriado municipal"), True)
            if timeutil.is_meal_day(day):
                wrong += 1
            sysadmin.delete_holiday(day.isoformat(), True)
            if not timeutil.is_meal_day(day):
                wrong += 1
    finally:
        stop.set()
        for t in threads:
            t.join(timeout=5)
    print(f"  40 alterações com 3 tarefas a consultar: {wrong} leituras erradas, {len(errors)} erros")
    if wrong or errors:
        print("  FALHA", errors[:3])
        raise SystemExit(1)
    print("Feriados: todos os testes passaram.")


if __name__ == "__main__":
    main()
