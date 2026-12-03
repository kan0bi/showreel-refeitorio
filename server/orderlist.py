"""Lista de pedidos para a cozinha: organizada por prato e por empresa.

Quando o prazo de um dia fecha (14h30 do dia útil anterior), a lista é gerada automaticamente,
guardada em data/pdfs/listas/ e enviada por email às contas que recebem relatórios.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import date

from . import config, db, mailer, pdfs, settings, timeutil
from .db import CATEGORIES, CATEGORY_LABELS

log = logging.getLogger("refeitorio.lista")


def build(meal_date: str) -> dict:
    """Dados da lista de pedidos de um dia, já organizados para a cozinha."""
    meal = date.fromisoformat(meal_date)
    with db.session() as conn:
        orders = db.day_orders(conn, meal_date)
        menu = db.menu_with_dishes(conn, meal_date)
    dishes: dict[tuple[str, str], dict] = {}
    companies: dict[str, dict] = {}
    for o in orders:
        key = (o["category"], o["dish_name"])
        d = dishes.setdefault(key, {"category": o["category"], "dish_name": o["dish_name"], "count": 0, "people": []})
        d["count"] += 1
        d["people"].append({"name": o["user_name"], "company": o["company"] or "—"})
        comp = o["company"] or "Sem empresa"
        c = companies.setdefault(comp, {"company": comp, **{k: 0 for k in CATEGORIES}, "total": 0})
        c[o["category"]] += 1
        c["total"] += 1
    order_cat = {c: i for i, c in enumerate(CATEGORIES)}
    company_order = {c: i for i, c in enumerate(config.COMPANIES)}
    dl = timeutil.deadline_for(meal)
    return {
        "meal_date": meal_date,
        "long_date": timeutil.long_date(meal),
        "deadline": dl.isoformat(timespec="minutes"),
        "deadline_text": f"{timeutil.WEEKDAYS[dl.weekday()]}, {dl.strftime('%d/%m')} às {dl.strftime('%Hh%M')}",
        "closed": not timeutil.orders_open(meal),
        "has_menu": bool(menu),
        "list_sent_at": menu["list_sent_at"] if menu else "",
        "list_status": menu["list_status"] if menu else "",
        "orders": orders,
        "totals": db.totals(orders, only_confirmed=False),
        "dishes": sorted(dishes.values(), key=lambda d: (order_cat.get(d["category"], 9), -d["count"], d["dish_name"])),
        "companies": sorted(companies.values(), key=lambda c: (company_order.get(c["company"], 99), c["company"])),
    }


def pdf(meal_date: str) -> tuple[bytes, str, dict]:
    data = build(meal_date)
    return pdfs.orders_list_pdf(data), f"lista-pedidos-{meal_date}.pdf", data


def send(meal_date: str, automatic: bool = False) -> tuple[str, list[str]]:
    """Gera, guarda e envia a lista. Devolve (estado, destinatários)."""
    data_pdf, filename, data = pdf(meal_date)
    folder = config.PDF_DIR / "listas" / meal_date
    folder.mkdir(parents=True, exist_ok=True)
    (folder / filename).write_bytes(data_pdf)
    if automatic and data["totals"]["total"] == 0:
        return "sem pedidos (não enviada)", []
    if not settings.configured("reports"):
        return "guardada (email não configurado)", []
    t = data["totals"]
    lines = "\n".join(f"  {d['count']:>3} x {CATEGORY_LABELS[d['category']]:<6} {d['dish_name']}" for d in data["dishes"])
    comps = "\n".join(f"  {c['company']}: {c['total']}" for c in data["companies"])
    meal = date.fromisoformat(meal_date)
    sent = mailer.send(
        subject=f"[Refeitório] Lista de pedidos — {timeutil.short_date(meal)} ({t['total']} refeições)",
        body=(f"Lista de pedidos para {timeutil.long_date(meal)}"
              f"{' — fechada automaticamente às ' + config.ORDER_DEADLINE_LABEL if automatic else ''}.\n\n"
              f"Carne: {t['carne']}   Peixe: {t['peixe']}   Vegan: {t['vegan']}   Total: {t['total']}\n\n"
              f"Por prato:\n{lines or '  (sem pedidos)'}\n\nPor empresa:\n{comps or '  —'}\n\n"
              "Segue em anexo a lista completa em PDF.\n— SHOWREEL REFEITORIO"),
        attachments=[(filename, data_pdf)], kind="reports")
    return "enviada", sent


def auto_print(meal_date: str) -> str:
    """Se ativado na Administração, imprime a lista na impressora de rede predefinida."""
    from . import printers
    if settings.get_raw().get("auto_print_list") != "1":
        return ""
    data_pdf, _name, data = pdf(meal_date)
    if data["totals"]["total"] == 0:
        return ""
    try:
        p = printers.print_pdf(data_pdf, f"Lista de pedidos {timeutil.short_date(date.fromisoformat(meal_date))}")
        return f" · impressa em «{p['name']}»"
    except printers.PrintError as exc:
        log.error("Impressão automática da lista de %s: %s", meal_date, exc)
        return f" · impressão falhou: {exc}"


def close_due_lists() -> list[str]:
    """Para cada dia cujo prazo já fechou e cuja lista ainda não foi tratada: gera e envia (uma só vez)."""
    if not config.AUTO_ORDERS_LIST:
        return []
    today = timeutil.today().isoformat()
    with db.session() as conn:
        rows = conn.execute("SELECT meal_date FROM menus WHERE meal_date >= ? AND list_sent_at = '' "
                            "ORDER BY meal_date", (today,)).fetchall()
    done = []
    for r in rows:
        meal_date = r["meal_date"]
        if timeutil.orders_open(date.fromisoformat(meal_date)):
            continue
        # reserva o dia antes de enviar, para nunca enviar duas vezes
        with db.session() as conn:
            claimed = conn.execute("UPDATE menus SET list_sent_at = ?, list_status = 'a enviar' "
                                   "WHERE meal_date = ? AND list_sent_at = ''",
                                   (timeutil.iso_now(), meal_date)).rowcount
        if not claimed:
            continue
        try:
            status, sent = send(meal_date, automatic=True)
            status = f"{status} para {', '.join(sent)}" if sent else status
            status += auto_print(meal_date)
        except mailer.MailError as exc:
            status = f"erro: {exc}"
            log.error("Lista de %s: %s", meal_date, exc)
        except Exception as exc:  # nunca deixar o agendador parar
            status = f"erro: {exc}"
            log.exception("Lista de %s", meal_date)
        with db.session() as conn:
            conn.execute("UPDATE menus SET list_status = ? WHERE meal_date = ?", (status[:300], meal_date))
        log.info("Lista de pedidos de %s: %s", meal_date, status)
        done.append(meal_date)
    return done


async def scheduler() -> None:
    """Verifica a cada minuto se algum prazo fechou."""
    while True:
        try:
            await asyncio.to_thread(close_due_lists)
        except Exception:
            log.exception("Agendador da lista de pedidos")
        await asyncio.sleep(60)
