"""Lista de pedidos para a cozinha: organizada por prato e por empresa.

Quando o prazo de um dia fecha (15h00 do dia útil anterior), a lista é gerada automaticamente,
guardada em data/pdfs/listas/ e enviada por email às contas que recebem relatórios.
Às 15h30 desse mesmo dia (AUTO_PRINT_TIME) a lista sai na impressora de rede predefinida — só a do
dia cujos pedidos fecharam nesse dia.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import date, timedelta

from . import config, db, mailer, pdfs, settings, timeutil
from .db import CATEGORIES, CATEGORY_LABELS, COUNT_CATEGORIES, dish_label

log = logging.getLogger("refeitorio.lista")


def build(meal_date: str) -> dict:
    """Dados da lista de pedidos de um dia, já organizados para a cozinha."""
    meal = date.fromisoformat(meal_date)
    with db.session() as conn:
        orders = db.day_orders(conn, meal_date)
        menu = db.menu_with_dishes(conn, meal_date)
    dishes: dict[tuple[str, str, str], dict] = {}
    companies: dict[str, dict] = {}
    for o in orders:
        key = (o["category"], o["kind"], o["dish_name"])
        d = dishes.setdefault(key, {"category": o["category"], "kind": o["kind"], "label": dish_label(o["category"], o["kind"]),
                                    "dish_name": o["dish_name"], "count": 0, "people": []})
        d["count"] += 1
        d["people"].append({"name": o["user_name"], "company": o["company"] or "—"})
        comp = o["company"] or "Sem empresa"
        c = companies.setdefault(comp, {"company": comp, **{k: 0 for k in COUNT_CATEGORIES}, "total": 0})
        c[o["category"]] += 1
        c["total"] += 1
    order_cat = {c: i for i, c in enumerate(COUNT_CATEGORIES)}
    company_order = {c: i for i, c in enumerate(config.COMPANIES)}
    with db.session() as conn:
        dinners = db.day_dinners(conn, meal_date)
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
        "dishes": sorted(dishes.values(), key=lambda d: (order_cat.get(d["category"], 9), d["kind"] != "vermelha",
                                                         -d["count"], d["dish_name"])),
        "companies": sorted(companies.values(), key=lambda c: (company_order.get(c["company"], 99), c["company"])),
        # jantares de convidados (sem escolha); ainda se podem marcar até às 14h30 do próprio dia
        "dinners": dinners,
        "dinner_label": config.DINNER_GUESTS_LABEL,
    }


def pdf(meal_date: str, mono: bool = False) -> tuple[bytes, str, dict]:
    data = build(meal_date)
    return pdfs.orders_list_pdf(data, mono=mono), f"lista-pedidos-{meal_date}.pdf", data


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
    lines = "\n".join(f"  {d['count']:>3} x {dish_label(d['category'], d.get('kind', '')):<6} {d['dish_name']}"
                      for d in data["dishes"])
    counts = "   ".join(f"{CATEGORY_LABELS[c]}: {t[c]}" for c in COUNT_CATEGORIES if c in CATEGORIES or t[c])
    comps = "\n".join(f"  {c['company']}: {c['total']}" for c in data["companies"])
    meal = date.fromisoformat(meal_date)
    sent = mailer.send(
        subject=f"[Refeitório] Lista de pedidos — {timeutil.short_date(meal)} ({t['total']} refeições)",
        body=(f"Lista de pedidos para {timeutil.long_date(meal)}"
              f"{' — fechada automaticamente às ' + config.ORDER_DEADLINE_LABEL if automatic else ''}.\n\n"
              f"{counts}   Total: {t['total']}\n\n"
              f"Por prato:\n{lines or '  (sem pedidos)'}\n\nPor empresa:\n{comps or '  —'}\n\n"
              + (f"Jantares de convidados (sem escolha): {len(data['dinners'])}\n"
                 + "".join(f"  {x['guest_name']} ({x['company'] or '—'}), convidado de {x['host_name']}\n" for x in data["dinners"])
                 + f"  (ainda se podem marcar até às {config.DINNER_GUESTS_LABEL} do próprio dia)\n\n" if data["dinners"] else "")
              + 
              "Segue em anexo a lista completa em PDF.\n— Grupo Nova Imagem Refeitório"),
        attachments=[(filename, data_pdf)], kind="reports")
    return "enviada", sent


def auto_print_enabled() -> bool:
    """Impressão automática da lista quando o prazo fecha: ligada por omissão (a Administração pode desligar)."""
    return settings.get_raw().get("auto_print_list", "1") != "0"


def auto_print_color() -> bool:
    """Impressão automática a cores (por omissão) ou a preto e branco — escolhida pela Administração."""
    return settings.get_raw().get("auto_print_color", "cor") != "pb"


def auto_print(meal_date: str) -> str:
    """Imprime de imediato a lista na impressora de rede predefinida. Devolve o texto para o estado da lista."""
    from . import printers
    if not auto_print_enabled():
        return ""
    color = auto_print_color()
    data_pdf, _name, data = pdf(meal_date, mono=not color)
    if data["totals"]["total"] == 0:
        return ""
    if not printers.list_saved():
        log.warning("Lista de %s: não há impressora de rede configurada para a impressão automática.", meal_date)
        return " · sem impressora configurada"
    try:
        p = printers.print_pdf(data_pdf, f"Lista de pedidos {timeutil.short_date(date.fromisoformat(meal_date))}",
                               color=color)
        modo = "a cores" if color else "a preto e branco"
        log.info("Lista de %s impressa %s em «%s».", meal_date, modo, p["name"])
        return f" · impressa {modo} em «{p['name']}»"
    except printers.PrintError as exc:
        log.error("Impressão automática da lista de %s: %s", meal_date, exc)
        return f" · impressão falhou: {exc}"


PRINT_WINDOW = timedelta(hours=3)


def print_time_for(meal: date):
    """Hora da impressão automática: 15h30 (AUTO_PRINT_TIME) do dia em que os pedidos fecham."""
    deadline = timeutil.deadline_for(meal)
    return deadline.replace(hour=config.AUTO_PRINT_HOUR, minute=config.AUTO_PRINT_MINUTE)


def print_due(meal: date) -> bool:
    """Imprime-se só o dia cujos pedidos fecharam HOJE, a partir das 15h30 (e até 3 horas depois, caso o
    servidor estivesse desligado à hora certa). Listas de outros dias nunca saem sozinhas na impressora."""
    at = print_time_for(meal)
    now = timeutil.now()
    return at.date() == now.date() and at <= now < at + PRINT_WINDOW


def print_due_lists() -> list[str]:
    """Às 15h30: imprime (uma só vez) a lista do dia cujos pedidos fecharam hoje."""
    if not config.AUTO_ORDERS_LIST or not auto_print_enabled():
        return []
    today = timeutil.today().isoformat()
    with db.session() as conn:
        rows = conn.execute("SELECT meal_date FROM menus WHERE meal_date > ? AND list_printed_at = '' "
                            "ORDER BY meal_date", (today,)).fetchall()
    done = []
    for r in rows:
        meal_date = r["meal_date"]
        meal = date.fromisoformat(meal_date)
        if not timeutil.is_meal_day(meal) or not print_due(meal):
            continue
        with db.session() as conn:  # reserva antes de imprimir, para nunca imprimir duas vezes
            claimed = conn.execute("UPDATE menus SET list_printed_at = ? WHERE meal_date = ? AND list_printed_at = ''",
                                   (timeutil.iso_now(), meal_date)).rowcount
        if not claimed:
            continue
        try:
            printed = auto_print(meal_date)
        except Exception as exc:  # nunca deixar o agendador parar
            printed = f" · impressão falhou: {exc}"
            log.exception("Impressão da lista de %s", meal_date)
        if printed:
            with db.session() as conn:
                conn.execute("UPDATE menus SET list_status = substr(list_status || ?, 1, 300) WHERE meal_date = ?",
                             (printed, meal_date))
        done.append(meal_date)
    return done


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
        meal = date.fromisoformat(meal_date)
        if not timeutil.is_meal_day(meal) or timeutil.now() < timeutil.deadline_for(meal):
            continue  # ainda aberto (ou dia sem almoços: fim de semana / feriado)
        # reserva o dia antes de enviar, para nunca enviar duas vezes
        with db.session() as conn:
            claimed = conn.execute("UPDATE menus SET list_sent_at = ?, list_status = 'a enviar' "
                                   "WHERE meal_date = ? AND list_sent_at = ''",
                                   (timeutil.iso_now(), meal_date)).rowcount
        if not claimed:
            continue
        # A impressão é à parte, às 15h30 (print_due_lists). Listas atrasadas (ex.: servidor desligado à hora
        # do fecho, ementa publicada depois do prazo) seguem por email mas não saem sozinhas na impressora.
        printed = ""
        if auto_print_enabled() and print_time_for(meal).date() != timeutil.now().date():
            printed = " · não impressa automaticamente (o prazo não fechou hoje)"
        # guardar e enviar por email
        try:
            status, sent = send(meal_date, automatic=True)
            status = f"{status} para {', '.join(sent)}" if sent else status
        except mailer.MailError as exc:
            status = f"erro no email: {exc}"
            log.error("Lista de %s: %s", meal_date, exc)
        except Exception as exc:
            status = f"erro: {exc}"
            log.exception("Lista de %s", meal_date)
        status += printed
        with db.session() as conn:
            conn.execute("UPDATE menus SET list_status = ? WHERE meal_date = ?", (status[:300], meal_date))
        log.info("Lista de pedidos de %s: %s", meal_date, status)
        done.append(meal_date)
    return done


async def scheduler() -> None:
    """No início de cada minuto: às 15:00:01 fecha e envia a lista por email; às 15:30:01 sai na impressora."""
    while True:
        try:
            await asyncio.to_thread(close_due_lists)
        except Exception:
            log.exception("Agendador da lista de pedidos")
        try:
            await asyncio.to_thread(print_due_lists)
        except Exception:
            log.exception("Impressão automática da lista de pedidos")
        now = timeutil.now()
        await asyncio.sleep(max(1.0, 61 - now.second - now.microsecond / 1_000_000))
