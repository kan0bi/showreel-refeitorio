"""Administração: contas de utilizadores, contas de email, listas de refeições e testes de impressora."""
from __future__ import annotations

import csv
import html
import io
import re
from datetime import date, timedelta
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import BaseModel

from . import config, db, mailer, pdfs, printers, security, settings, timeutil, verify
from .app import _session, require_sysadmin
from .db import CATEGORIES, CATEGORY_LABELS, CATEGORY_ORDER_SQL, COUNT_CATEGORIES, ROLE_LABELS, ROLES, dish_label

# Contas que só ficam ativas depois de a pessoa confirmar o email
VERIFIED_ROLES = ("sysadmin", "kitchen")

router = APIRouter()
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


# =========================================================================== utilizadores

class UserIn(BaseModel):
    name: str
    email: str
    role: str = "user"
    password: str | None = None
    active: bool = True
    company: str = ""
    can_invite: bool = False   # pode pedir almoço para convidados (separador «Convites»)


def _clean_user(body: UserIn, creating: bool) -> tuple[str, str]:
    name = " ".join(body.name.split())
    email = body.email.strip().lower()
    if len(name) < 2 or len(name) > 80:
        raise HTTPException(400, "Indique o nome (2 a 80 caracteres).")
    if not EMAIL_RE.match(email) or len(email) > 120:
        raise HTTPException(400, "Indique um email válido.")
    if body.role not in ROLES:
        raise HTTPException(400, "Tipo de conta inválido.")
    if body.company and body.company not in config.COMPANIES:
        raise HTTPException(400, "Empresa inválida.")
    if body.role == "user" and not body.company:
        raise HTTPException(400, "Escolha a empresa do colaborador: " + ", ".join(config.COMPANIES) + ".")
    if creating and (not body.password or len(body.password) < 6):
        raise HTTPException(400, "A palavra-passe deve ter pelo menos 6 caracteres.")
    if body.password and len(body.password) < 6:
        raise HTTPException(400, "A palavra-passe deve ter pelo menos 6 caracteres.")
    return name, email


@router.get("/api/sys/users")
def list_users(role: str = "", _: bool = Depends(require_sysadmin)):
    sql = """SELECT u.id, u.name, u.email, u.role, u.active, u.created_at, u.email_verified, u.company,
                    u.avatar_emoji AS emoji, (SELECT a.updated_at FROM user_avatars a WHERE a.user_id = u.id) AS avatar_at,
                    u.can_invite, (SELECT COUNT(*) FROM guest_orders g WHERE g.host_user_id = u.id) AS guests,
                    (SELECT COUNT(*) FROM orders o WHERE o.user_id = u.id) AS orders
               FROM users u"""
    params: tuple = ()
    if role in ROLES:
        sql += " WHERE u.role = ?"
        params = (role,)
    sql += (" ORDER BY CASE u.role WHEN 'sysadmin' THEN 0 WHEN 'kitchen' THEN 1 ELSE 2 END,"
            " u.name COLLATE NOCASE")
    with db.session() as conn:
        rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
    for r in rows:
        r["role_label"] = ROLE_LABELS.get(r["role"], r["role"])
    return {"users": rows}


def _me(request: Request) -> int | None:
    s = _session(request)
    return s.get("u") if s else None


def _send_confirmation(request: Request, user_id: int) -> dict:
    try:
        return verify.send(request, user_id)
    except mailer.MailError as exc:
        return {"sent": False, "link": None, "error": str(exc),
                "message": f"A conta ficou por confirmar, mas o email de confirmação falhou: {exc}"}


@router.post("/api/sys/users")
def create_user(body: UserIn, request: Request, _: bool = Depends(require_sysadmin)):
    name, email = _clean_user(body, creating=True)
    if body.role == "sysadmin" and len(body.password or "") < 8:
        raise HTTPException(400, "A palavra-passe de Administração deve ter pelo menos 8 caracteres.")
    with db.session() as conn:
        if conn.execute("SELECT 1 FROM users WHERE email = ?", (email,)).fetchone():
            raise HTTPException(409, "Já existe uma conta com este email.")
        user_id = conn.execute(
            "INSERT INTO users (name, email, password_hash, created_at, role, active, email_verified, company, "
            "can_invite) VALUES (?,?,?,?,?,?,?,?,?)",
            (name, email, security.hash_password(body.password or ""), timeutil.iso_now(), body.role,
             1 if body.active else 0, 0 if body.role in VERIFIED_ROLES else 1, body.company,
             1 if body.can_invite and body.role != "kitchen" else 0)).lastrowid
    if body.role in VERIFIED_ROLES:
        result = _send_confirmation(request, user_id)
        kind = "de Administração" if body.role == "sysadmin" else "da cozinha"
        return {"ok": True, **result,
                "message": f"Conta {kind} criada para {name}. " + result["message"]}
    return {"ok": True, "message": f"Conta de {ROLE_LABELS[body.role].lower()} criada para {name}."}


@router.put("/api/sys/users/{user_id}")
def update_user(user_id: int, body: UserIn, request: Request, _: bool = Depends(require_sysadmin)):
    name, email = _clean_user(body, creating=False)
    me = _me(request)
    with db.session() as conn:
        current = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if not current:
            raise HTTPException(404, "Conta não encontrada.")
        if user_id == me and (not body.active or body.role != "sysadmin"):
            raise HTTPException(400, "Não pode desativar nem mudar o tipo da sua própria conta.")
        if conn.execute("SELECT 1 FROM users WHERE email = ? AND id <> ?", (email, user_id)).fetchone():
            raise HTTPException(409, "Já existe outra conta com este email.")
        if body.role == "sysadmin" and body.password and len(body.password) < 8:
            raise HTTPException(400, "A palavra-passe de Administração deve ter pelo menos 8 caracteres.")
        conn.execute("UPDATE users SET name = ?, email = ?, role = ?, active = ?, company = ?, can_invite = ? WHERE id = ?",
                     (name, email, body.role, 1 if body.active else 0, body.company,
                      1 if body.can_invite and body.role != "kitchen" else 0, user_id))
        if body.password:
            conn.execute("UPDATE users SET password_hash = ? WHERE id = ?",
                         (security.hash_password(body.password), user_id))
        if body.role not in VERIFIED_ROLES:
            conn.execute("UPDATE users SET email_verified = 1, verify_token = '' WHERE id = ?", (user_id,))
    msg = "Conta atualizada." + (" Palavra-passe alterada." if body.password else "")
    # Passou a ser conta de Administração/cozinha, ou mudou de email: tem de ser (re)confirmada por email
    if body.role in VERIFIED_ROLES and (current["role"] != body.role or current["email"] != email):
        result = _send_confirmation(request, user_id)
        return {"ok": True, **result, "message": msg + " " + result["message"]}
    return {"ok": True, "message": msg}


@router.post("/api/sys/users/{user_id}/resend")
def resend_user_confirmation(user_id: int, request: Request, _: bool = Depends(require_sysadmin)):
    with db.session() as conn:
        user = conn.execute("SELECT id FROM users WHERE id = ? AND role IN ('sysadmin','kitchen') "
                            "AND email_verified = 0", (user_id,)).fetchone()
    if not user:
        raise HTTPException(404, "Esta conta não está por confirmar.")
    try:
        return {"ok": True, **verify.send(request, user_id)}
    except mailer.MailError as exc:
        raise HTTPException(502, str(exc))


@router.delete("/api/sys/users/{user_id}")
def remove_user(user_id: int, request: Request, _: bool = Depends(require_sysadmin)):
    if user_id == _me(request):
        raise HTTPException(400, "Não pode remover a sua própria conta.")
    with db.session() as conn:
        conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
    return {"ok": True, "message": "Conta removida."}


# =========================================================================== contas de email

class SmtpIn(BaseModel):
    host: str = ""
    port: int = 587
    user: str = ""
    password: str | None = None   # None/"" = manter a atual
    secure: bool = False
    starttls: bool = True
    sender: str = ""


class RecipientIn(BaseModel):
    name: str = ""
    email: str
    receive_orders: bool = True
    receive_reports: bool = True
    active: bool = True


class TestMailIn(BaseModel):
    to: str = ""


@router.get("/api/sys/email")
def email_settings(_: bool = Depends(require_sysadmin)):
    s = settings.mail()
    raw = settings.get_raw()
    with db.session() as conn:
        recips = [dict(r) for r in conn.execute("SELECT * FROM email_recipients ORDER BY id").fetchall()]
    from . import config
    return {
        "smtp": {"host": s.host, "port": s.port, "user": s.user, "has_password": bool(s.password),
                 "secure": s.secure, "starttls": s.starttls, "sender": s.sender, "source": s.source,
                 "saved_in_app": bool(raw.get("smtp_host"))},
        "recipients": recips,
        "env_kitchen_email": config.KITCHEN_EMAIL,
        "effective_orders": settings.recipients("orders"),
        "effective_reports": settings.recipients("reports"),
    }


@router.put("/api/sys/email/smtp")
def save_smtp(body: SmtpIn, _: bool = Depends(require_sysadmin)):
    host = body.host.strip()
    if not host:
        settings.clear_smtp()
        return {"ok": True, "message": "Conta de envio removida da app: passa a ser usada a do ficheiro .env."}
    if not (1 <= body.port <= 65535):
        raise HTTPException(400, "Porta inválida.")
    if body.sender and not EMAIL_RE.match(body.sender.strip()):
        raise HTTPException(400, "O remetente tem de ser um email válido.")
    values = {"smtp_host": host, "smtp_port": str(body.port), "smtp_user": body.user.strip(),
              "smtp_secure": "true" if body.secure else "false",
              "smtp_starttls": "true" if body.starttls else "false", "smtp_from": body.sender.strip()}
    if body.password:
        values["smtp_pass"] = body.password
    elif not settings.get_raw().get("smtp_host"):
        # primeira gravação na app sem palavra-passe: reaproveita a do .env, se existir
        values["smtp_pass"] = settings.mail().password
    settings.save(values)
    return {"ok": True, "message": "Conta de envio guardada."}


def _clean_recipient(body: RecipientIn) -> str:
    email = body.email.strip().lower()
    if not EMAIL_RE.match(email):
        raise HTTPException(400, "Indique um email válido.")
    return email


@router.post("/api/sys/email/recipients")
def add_recipient(body: RecipientIn, _: bool = Depends(require_sysadmin)):
    email = _clean_recipient(body)
    with db.session() as conn:
        if conn.execute("SELECT 1 FROM email_recipients WHERE email = ?", (email,)).fetchone():
            raise HTTPException(409, "Este email já está na lista.")
        conn.execute("INSERT INTO email_recipients (name, email, receive_orders, receive_reports, active, created_at) "
                     "VALUES (?,?,?,?,?,?)", (body.name.strip()[:80], email, int(body.receive_orders),
                                              int(body.receive_reports), int(body.active), timeutil.iso_now()))
    return {"ok": True, "message": f"{email} adicionado."}


@router.put("/api/sys/email/recipients/{rid}")
def update_recipient(rid: int, body: RecipientIn, _: bool = Depends(require_sysadmin)):
    email = _clean_recipient(body)
    with db.session() as conn:
        if conn.execute("SELECT 1 FROM email_recipients WHERE email = ? AND id <> ?", (email, rid)).fetchone():
            raise HTTPException(409, "Este email já está na lista.")
        conn.execute("UPDATE email_recipients SET name=?, email=?, receive_orders=?, receive_reports=?, active=? "
                     "WHERE id=?", (body.name.strip()[:80], email, int(body.receive_orders),
                                    int(body.receive_reports), int(body.active), rid))
    return {"ok": True, "message": "Conta de email atualizada."}


@router.delete("/api/sys/email/recipients/{rid}")
def delete_recipient(rid: int, _: bool = Depends(require_sysadmin)):
    with db.session() as conn:
        conn.execute("DELETE FROM email_recipients WHERE id = ?", (rid,))
    return {"ok": True, "message": "Conta de email removida."}


@router.post("/api/sys/email/test")
def send_test(body: TestMailIn, _: bool = Depends(require_sysadmin)):
    to = body.to.strip()
    if to and not EMAIL_RE.match(to):
        raise HTTPException(400, "Indique um email válido.")
    try:
        sent = mailer.send("[Refeitório] Teste de email",
                           "Este é um email de teste enviado pela Administração do Grupo Nova Imagem Refeitório.\n"
                           f"Enviado em {timeutil.now().strftime('%d/%m/%Y %H:%M')}.\n"
                           "Se o recebeu, a conta de envio está a funcionar.",
                           to=to or None, kind="orders")
    except mailer.MailError as exc:
        raise HTTPException(502, str(exc))
    return {"ok": True, "message": f"Email de teste enviado para {', '.join(sent)}."}


# =========================================================================== listas de refeições

def _meal_list(dfrom: str, dto: str, category: str, user_id: int | None, status: str, company: str = "") -> dict:
    try:
        start, end = date.fromisoformat(dfrom), date.fromisoformat(dto)
    except ValueError:
        raise HTTPException(400, "Datas inválidas.")
    if end < start:
        raise HTTPException(400, "A data final tem de ser igual ou posterior à data inicial.")
    if (end - start).days > 366:
        raise HTTPException(400, "Escolha um período de no máximo um ano.")
    # reservas + convidados (os convidados contam para quem os convidou: colaborador e empresa)
    sql = """SELECT o.id, o.meal_date, o.category, o.kind, o.dish_name, o.created_at, o.updated_at, o.confirmed_at,
                    o.user_id, o.user_name, o.user_email, o.company, o.is_guest, o.host_name
               FROM (""" + db.MEALS_SQL + """) o
              WHERE o.meal_date BETWEEN ? AND ?"""
    params: list = [start.isoformat(), end.isoformat()]
    if category in COUNT_CATEGORIES:
        sql += " AND o.category = ?"
        params.append(category)
    if user_id:
        sql += " AND o.user_id = ?"
        params.append(user_id)
    if company in config.COMPANIES:
        sql += " AND o.company = ?"
        params.append(company)
    if status == "confirmados":
        sql += " AND o.confirmed_at IS NOT NULL"
    elif status == "por_confirmar":
        sql += " AND o.confirmed_at IS NULL"
    sql += (" ORDER BY o.meal_date, " + CATEGORY_ORDER_SQL.format(col="o.category") + ","
            " o.user_name COLLATE NOCASE")
    with db.session() as conn:
        rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
        who = conn.execute("SELECT name FROM users WHERE id = ?", (user_id,)).fetchone() if user_id else None

    per_day: dict[str, dict] = {}
    per_dish: dict[tuple[str, str, str], int] = {}
    per_company: dict[str, dict] = {}
    totals = {c: 0 for c in COUNT_CATEGORIES}
    confirmed = 0
    for r in rows:
        d = per_day.setdefault(r["meal_date"], {"meal_date": r["meal_date"], **{c: 0 for c in COUNT_CATEGORIES},
                                                "total": 0, "confirmed": 0})
        d[r["category"]] += 1
        d["total"] += 1
        totals[r["category"]] += 1
        key = (r["category"], r["kind"], r["dish_name"])
        per_dish[key] = per_dish.get(key, 0) + 1
        comp = per_company.setdefault(r["company"] or "Sem empresa",
                                      {"company": r["company"] or "Sem empresa", **{c: 0 for c in COUNT_CATEGORIES}, "total": 0})
        comp[r["category"]] += 1
        comp["total"] += 1
        if r["confirmed_at"]:
            d["confirmed"] += 1
            confirmed += 1
        r["long_date"] = timeutil.long_date(date.fromisoformat(r["meal_date"]))
    totals.update(db.meat_counts(rows))

    parts = [f"{timeutil.short_date(start)} a {timeutil.short_date(end)}"]
    if category in COUNT_CATEGORIES:
        parts.append(CATEGORY_LABELS[category])
    if company in config.COMPANIES:
        parts.append(company)
    if who:
        parts.append(who["name"])
    parts.append({"confirmados": "só confirmados", "por_confirmar": "só por confirmar"}.get(status, "todas as reservas"))
    return {
        "from": start.isoformat(), "to": end.isoformat(), "label": " · ".join(parts),
        "rows": rows,
        "per_day": list(per_day.values()),
        "per_dish": [{"category": c, "kind": kd, "label": dish_label(c, kd), "dish_name": n, "count": k}
                     for (c, kd, n), k in sorted(per_dish.items(), key=lambda x: (
                         COUNT_CATEGORIES.index(x[0][0]) if x[0][0] in COUNT_CATEGORIES else 99, x[0][1] != "vermelha", -x[1]))],
        "per_company": sorted(per_company.values(), key=lambda c: (
            config.COMPANIES.index(c["company"]) if c["company"] in config.COMPANIES else 99, c["company"])),
        "totals": {**totals, "total": len(rows), "confirmed": confirmed},
    }


def _list_args(request: Request) -> dict:
    q = request.query_params
    today = timeutil.today()
    uid = q.get("utilizador") or ""
    return {
        "dfrom": q.get("de") or today.replace(day=1).isoformat(),
        "dto": q.get("ate") or (today + timedelta(days=7)).isoformat(),
        "category": q.get("categoria") or "",
        "user_id": int(uid) if uid.isdigit() else None,
        "status": q.get("estado") or "",
        "company": q.get("empresa") or "",
    }


@router.get("/api/sys/meals")
def meals(request: Request, _: bool = Depends(require_sysadmin)):
    return _meal_list(**_list_args(request))


@router.get("/api/sys/meals/pdf")
def meals_pdf(request: Request, download: int = 0, _: bool = Depends(require_sysadmin)):
    data = _meal_list(**_list_args(request))
    pdf = pdfs.meals_list_pdf(data)
    name = f"lista-refeicoes-{data['from']}-a-{data['to']}.pdf"
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'{"attachment" if download else "inline"}; filename="{name}"'})


def _csv_bytes(data: dict) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["Data", "Dia", "Nome", "Empresa", "Email", "Categoria", "Prato", "Registo", "Presença confirmada"])
    for r in data["rows"]:
        w.writerow([timeutil.short_date(date.fromisoformat(r["meal_date"])), r["long_date"].split(",")[0],
                    r["user_name"], r["company"], r["user_email"], dish_label(r["category"], r.get("kind", "")),
                    r["dish_name"],
                    timeutil.fmt_datetime(r["updated_at"]), timeutil.fmt_datetime(r["confirmed_at"]) or "não"])
    return ("﻿" + buf.getvalue()).encode("utf-8")  # BOM para o Excel abrir os acentos corretamente


@router.get("/api/sys/meals/csv")
def meals_csv(request: Request, _: bool = Depends(require_sysadmin)):
    data = _meal_list(**_list_args(request))
    name = f"lista-refeicoes-{data['from']}-a-{data['to']}.csv"
    return Response(_csv_bytes(data), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.post("/api/sys/meals/email")
def meals_email(request: Request, _: bool = Depends(require_sysadmin)):
    data = _meal_list(**_list_args(request))
    pdf = pdfs.meals_list_pdf(data)
    name = f"lista-refeicoes-{data['from']}-a-{data['to']}"
    t = data["totals"]
    try:
        sent = mailer.send(
            subject=f"[Refeitório] Lista de refeições — {data['label']}",
            body=(f"Lista de refeições: {data['label']}\n\n"
                  + "".join(f"{CATEGORY_LABELS[c]}: {t[c]}\n" for c in COUNT_CATEGORIES if c in CATEGORIES or t[c])
                  + f"Total: {t['total']} (confirmadas: {t['confirmed']})\n\n"
                  "Seguem em anexo o PDF e a folha de cálculo (CSV).\n— Grupo Nova Imagem Refeitório"),
            attachments=[(name + ".pdf", pdf), (name + ".csv", _csv_bytes(data))], kind="reports")
    except mailer.MailError as exc:
        raise HTTPException(502, str(exc))
    return {"ok": True, "message": f"Lista enviada para {', '.join(sent)}."}


def _is_sysadmin(request: Request) -> bool:
    s = _session(request)
    return bool(s and s.get("r") == "sysadmin")


@router.get("/admin/imprimir-lista", response_class=HTMLResponse)
def print_list(request: Request):
    if not _is_sysadmin(request):
        return RedirectResponse("/#/admin", status_code=303)
    data = _meal_list(**_list_args(request))
    e = html.escape
    t = data["totals"]
    day_cats = db.count_columns(data["per_day"])
    comp_cats = db.count_columns(data["per_company"])
    day_rows = "".join(
        f"<tr><td>{timeutil.short_date(date.fromisoformat(d['meal_date']))}</td>"
        + "".join(f"<td>{d[c]}</td>" for c in day_cats) + f"<td><b>{d['total']}</b></td>"
        f"<td>{d['confirmed']}</td></tr>" for d in data["per_day"]) or \
        f"<tr><td colspan='{len(day_cats) + 3}' class='empty'>Sem refeições no período.</td></tr>"
    detail = "".join(
        f"<tr><td>{timeutil.short_date(date.fromisoformat(r['meal_date']))}</td><td>{e(r['user_name'])}</td><td>{e(r['company'] or '—')}</td>"
        f"<td><span class='cat {r['category']}'>{dish_label(r['category'], r.get('kind', ''))}</span></td>"
        f"<td>{e(r['dish_name'])}</td><td>{'✓ ' + timeutil.fmt_time(r['confirmed_at']) if r['confirmed_at'] else '—'}</td></tr>"
        for r in data["rows"]) or "<tr><td colspan='6' class='empty'>Sem refeições no período.</td></tr>"
    dishes = "".join(f"<li><span class='cat {d['category']}'>{dish_label(d['category'], d.get('kind', ''))}</span> "
                     f"{d['count']} × {e(d['dish_name'])}</li>" for d in data["per_dish"]) or "<li>—</li>"
    companies = "".join(f"<tr><td>{e(c['company'])}</td>" + "".join(f"<td>{c[k]}</td>" for k in comp_cats)
                        + f"<td><b>{c['total']}</b></td></tr>" for c in data["per_company"]) \
        or f"<tr><td colspan='{len(comp_cats) + 2}' class='empty'>—</td></tr>"
    cat_th = "".join(f"<th>{db.COLUMN_LABELS[c]}</th>" for c in day_cats)
    comp_th = "".join(f"<th>{db.COLUMN_LABELS[c]}</th>" for c in comp_cats)
    boxes = ("".join(f"<div class='box {css}'><span>{label}</span><b>{t.get(key, 0)}</b>"
                     + (f"<small>{db.box_note(t, key)}</small>" if db.box_note(t, key) else "") + "</div>"
                     for key, label, css in db.boxes_for(t))
             + f"<div class='box total'><span>Total</span><b>{t['total']}</b></div>")
    qs = urlencode({k: v for k, v in request.query_params.items()})
    page = f"""<!doctype html><html lang="pt-PT"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Lista de refeições — {e(data['label'])}</title><link rel="stylesheet" href="/static/css/print.css"></head><body>
<div class="toolbar no-print"><button onclick="window.print()">🖨️ Imprimir</button>
<a href="/api/sys/meals/pdf?{qs}&download=1">⬇️ PDF</a><a href="/api/sys/meals/csv?{qs}">⬇️ Excel (CSV)</a>
<button onclick="window.close()">Fechar</button></div>
<main class="sheet">
<header class="brand"><div class="brand-id"><img src="/static/img/logo-gni-claro.png" alt="Grupo Nova Imagem"><span>REFEITÓRIO</span></div><small>Lista de refeições</small></header>
<h1>Lista de refeições</h1><p class="date">{e(data['label'])}</p>
<section class="totals">{boxes}</section>
<h2>Resumo por dia</h2>
<table><thead><tr><th>Data</th>{cat_th}<th>Total</th><th>Confirmadas</th></tr></thead>
<tbody>{day_rows}</tbody></table>
<h2>Totais por prato</h2><ul class="dishlist">{dishes}</ul>
<h2>Por empresa</h2>
<table><thead><tr><th>Empresa</th>{comp_th}<th>Total</th></tr></thead><tbody>{companies}</tbody></table>
<h2>Detalhe</h2>
<table><thead><tr><th>Data</th><th>Nome</th><th>Empresa</th><th>Categoria</th><th>Prato</th><th>Presença</th></tr></thead>
<tbody>{detail}</tbody></table>
<footer>Gerado em {timeutil.now().strftime('%d/%m/%Y %H:%M')} · Grupo Nova Imagem · Refeitório</footer></main>
<script>window.addEventListener('load', () => setTimeout(() => window.print(), 400));</script></body></html>"""
    return HTMLResponse(page)


# =========================================================================== testes de impressora

@router.get("/api/sys/printer-test.pdf")
def printer_test_pdf(_: bool = Depends(require_sysadmin)):
    return Response(pdfs.printer_test_pdf(), media_type="application/pdf",
                    headers={"Content-Disposition": 'inline; filename="teste-impressora-a4.pdf"'})


@router.get("/admin/teste-impressora", response_class=HTMLResponse)
def printer_test_page(request: Request, tipo: str = "a4"):
    if not _is_sysadmin(request):
        return RedirectResponse("/#/admin", status_code=303)
    stamp = timeutil.now().strftime("%d/%m/%Y %H:%M:%S")
    toolbar = ("<div class='toolbar no-print'><button onclick='window.print()'>🖨️ Imprimir teste</button>"
               "<button onclick='window.close()'>Fechar</button></div>")
    if tipo == "talao":
        body = f"""<main class="ticket">
<div class="t-brand"><img src="/static/img/logo-gni.png" alt="Grupo Nova Imagem"><small>REFEITÓRIO</small></div>
<p class="t-center"><b>TESTE DE IMPRESSORA</b><br>Talão 80 mm</p><hr>
<p>Data: {stamp}</p>
<p class="t-big">Carne ........ 12<br>Peixe ........ 8<br>Vegan ........ 5</p><hr>
<p class="t-center t-xl">TOTAL 25</p><hr>
<p>Acentos: ã õ ç á é í ó ú à â ê ô<br>ÃÕÇÁÉÍÓÚ €</p>
<p class="t-center">|||||||||||||||||||||||||||||||</p>
<p class="t-center">— fim do teste —</p></main>"""
        css = """@page { size: 80mm auto; margin: 3mm; }
.ticket { width: 72mm; margin: 16px auto; background: #fff; padding: 4mm; font-family: 'Courier New', monospace; font-size: 11pt; color: #000; box-shadow: 0 6px 24px rgba(0,0,0,.15); }
.t-brand { text-align: center; font-weight: 900; } .t-brand img { display: block; width: 46mm; margin: 0 auto 2mm; filter: grayscale(1) contrast(1.4); } .t-brand small { font-size: 11pt; letter-spacing: .35em; }
.t-center { text-align: center; } .t-big { font-size: 12pt; } .t-xl { font-size: 18pt; font-weight: 900; }
hr { border: 0; border-top: 1px dashed #000; }
@media print { .ticket { margin: 0; box-shadow: none; width: auto; } }"""
    else:
        swatches = "".join(f"<div style='background:{c}'>{n}</div>" for n, c in (
            ("Ciano", "#00a3e0"), ("Magenta", "#e6007e"), ("Amarelo", "#ffed00"), ("Preto", "#000"),
            ("Carne", "#c0392b"), ("Peixe", "#1f6fb2"), ("Vegan", "#2e8b57"), ("Dieta", "#8e44ad")))
        greys = "".join(f"<div style='background:rgb({v},{v},{v})'></div>" for v in range(0, 256, 32))
        sizes = "".join(f"<p style='font-size:{s}pt;margin:2px 0'>{s} pt — Almoço de bacalhau à Brás</p>" for s in (8, 10, 12, 16, 24))
        body = f"""<main class="sheet test">
<div class="corner tl"></div><div class="corner tr"></div><div class="corner bl"></div><div class="corner br"></div>
<header class="brand"><div class="brand-id"><img src="/static/img/logo-gni-claro.png" alt="Grupo Nova Imagem"><span>REFEITÓRIO</span></div><small>Teste de impressora A4</small></header>
<h1>Página de teste A4</h1><p class="date">Impresso em {stamp}</p>
<h2>1. Margens</h2><p>Os quatro cantos em L devem aparecer completos. A régua abaixo deve medir exatamente 10 cm.</p>
<div class="ruler">{''.join(f'<span>{i}</span>' for i in range(11))}</div>
<h2>2. Cores</h2><div class="swatches">{swatches}</div>
<h2>3. Tons de cinzento</h2><div class="greys">{greys}</div>
<h2>4. Tamanhos de letra</h2>{sizes}
<h2>5. Caracteres portugueses</h2><p style="font-size:14pt">ã õ ç á é í ó ú à â ê ô · Ã Õ Ç Á É Í Ó Ú · € º ª</p>
<h2>6. Tabela de exemplo</h2>
<table><thead><tr><th>N.º</th><th>Nome</th><th>Categoria</th><th>Prato</th></tr></thead><tbody>
<tr><td>1</td><td>Nome de exemplo</td><td><span class="cat carne">Carne</span></td><td>Bife grelhado</td></tr>
<tr><td>2</td><td>Nome de exemplo</td><td><span class="cat peixe">Peixe</span></td><td>Bacalhau à Brás</td></tr>
<tr><td>3</td><td>Nome de exemplo</td><td><span class="cat vegan">Vegan</span></td><td>Caril de grão</td></tr></tbody></table>
<footer>Se tudo estiver legível e alinhado, a impressora está pronta para os relatórios do refeitório.</footer></main>"""
        css = """.test { position: relative; }
.corner { position: absolute; width: 12mm; height: 12mm; border: 0 solid #000; }
.corner.tl { top: 4mm; left: 4mm; border-top-width: 2px; border-left-width: 2px; }
.corner.tr { top: 4mm; right: 4mm; border-top-width: 2px; border-right-width: 2px; }
.corner.bl { bottom: 4mm; left: 4mm; border-bottom-width: 2px; border-left-width: 2px; }
.corner.br { bottom: 4mm; right: 4mm; border-bottom-width: 2px; border-right-width: 2px; }
.ruler { width: 100mm; height: 9mm; border: 1px solid #000; display: flex; position: relative; background: repeating-linear-gradient(90deg, #000 0 1px, transparent 1px 10mm); }
.ruler span { width: 10mm; font-size: 7pt; padding: 1mm 0 0 1mm; }
.ruler span:last-child { width: 0; }
.swatches { display: grid; grid-template-columns: repeat(4, 1fr); gap: 4px; }
.swatches div { height: 14mm; color: #fff; font-weight: 700; display: flex; align-items: flex-end; padding: 4px; font-size: 9pt; text-shadow: 0 0 2px #000; }
.greys { display: grid; grid-template-columns: repeat(8, 1fr); height: 12mm; border: 1px solid #000; }
@media print { .test { min-height: 267mm; } }"""
    page = f"""<!doctype html><html lang="pt-PT"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Teste de impressora</title>
<link rel="stylesheet" href="/static/css/print.css"><style>{css}</style></head><body>{toolbar}{body}
<script>window.addEventListener('load', () => setTimeout(() => window.print(), 400));</script></body></html>"""
    return HTMLResponse(page)


# =========================================================================== impressoras da rede

class PrinterIn(BaseModel):
    name: str = ""
    host: str
    port: int = 631
    protocol: str = "ipp"
    path: str = "/ipp/print"


class ScanIn(BaseModel):
    network: str = ""


class PrintSettingsIn(BaseModel):
    auto_print_list: bool | None = None
    auto_print_color: str | None = None  # "cor" ou "pb" (preto e branco)


def _auto_print_enabled() -> bool:
    from . import orderlist
    return orderlist.auto_print_enabled()


@router.get("/api/sys/printers")
def list_printers(_: bool = Depends(require_sysadmin)):
    return {"printers": printers.list_saved(), "network": printers.default_network(),
            "server_ip": printers.local_ip(), "auto_print_list": _auto_print_enabled(),
            "auto_print_color": "cor" if orderlist_color() else "pb"}


def orderlist_color() -> bool:
    from . import orderlist
    return orderlist.auto_print_color()


@router.post("/api/sys/printers/scan")
def scan_printers(body: ScanIn, _: bool = Depends(require_sysadmin)):
    try:
        result = printers.scan(body.network or None)
    except printers.PrintError as exc:
        raise HTTPException(400, str(exc))
    saved = {(p["host"], p["port"]) for p in printers.list_saved()}
    for p in result["printers"]:
        p["saved"] = (p["host"], p["port"]) in saved
    return result


@router.post("/api/sys/printers")
def add_printer(body: PrinterIn, _: bool = Depends(require_sysadmin)):
    if not (1 <= body.port <= 65535):
        raise HTTPException(400, "Porta inválida.")
    try:
        p = printers.add(body.name, body.host, body.port, body.protocol, body.path)
    except printers.PrintError as exc:
        raise HTTPException(400, str(exc))
    warn = " Atenção: esta impressora não indica suporte para PDF — faça uma impressão de teste." if p["pdf_ok"] == 0 else ""
    return {"ok": True, "printer": p, "message": f"Impressora «{p['name']}» adicionada.{warn}"}


@router.put("/api/sys/printers/settings")
def save_print_settings(body: PrintSettingsIn, _: bool = Depends(require_sysadmin)):
    msgs = []
    if body.auto_print_color is not None:
        if body.auto_print_color not in ("cor", "pb"):
            raise HTTPException(400, "Escolha «cor» ou «pb» (preto e branco).")
        settings.save({"auto_print_color": body.auto_print_color})
        msgs.append("A impressão automática passa a sair " +
                    ("a cores." if body.auto_print_color == "cor" else "a preto e branco."))
    if body.auto_print_list is not None:
        settings.save({"auto_print_list": "1" if body.auto_print_list else "0"})
        msgs.append("Impressão automática da lista de pedidos " + ("ativada." if body.auto_print_list else "desativada."))
    if not msgs:
        raise HTTPException(400, "Nada para alterar.")
    return {"ok": True, "message": " ".join(msgs)}


@router.put("/api/sys/printers/{printer_id}/default")
def default_printer(printer_id: int, _: bool = Depends(require_sysadmin)):
    printers.set_default(printer_id)
    return {"ok": True, "message": "Impressora predefinida alterada."}


@router.delete("/api/sys/printers/{printer_id}")
def delete_printer(printer_id: int, _: bool = Depends(require_sysadmin)):
    printers.remove(printer_id)
    return {"ok": True, "message": "Impressora removida."}


@router.post("/api/sys/printers/{printer_id}/test")
def test_printer(printer_id: int, _: bool = Depends(require_sysadmin)):
    try:
        p = printers.print_pdf(pdfs.printer_test_pdf(), "Teste de impressora - Refeitorio", printer_id)
    except printers.PrintError as exc:
        raise HTTPException(502, str(exc))
    return {"ok": True, "message": f"Página de teste enviada para «{p['name']}»."}

# =========================================================================== feriados (dias sem almoços)

class HolidayIn(BaseModel):
    date: str               # AAAA-MM-DD
    name: str = ""
    yearly: bool = False    # repete todos os anos (ex.: feriado municipal)


class HolidaySettingsIn(BaseModel):
    carnaval: bool = False


def _extra_holidays() -> list[dict]:
    import json
    try:
        items = json.loads(settings.get_raw().get("extra_holidays") or "[]")
        return [i for i in items if isinstance(i, dict) and i.get("date")]
    except ValueError:
        return []


def _save_extra_holidays(items: list[dict]) -> None:
    import json
    settings.save({"extra_holidays": json.dumps(items, ensure_ascii=False)})
    timeutil.invalidate_holidays(items, settings.get_raw().get("holiday_carnaval") == "1")


@router.get("/api/sys/holidays")
def list_holidays(ano: int = 0, _: bool = Depends(require_sysadmin)):
    year = ano or timeutil.today().year
    national = timeutil.national_holidays(year)
    all_days = timeutil.holidays(year)
    return {
        "year": year,
        "carnaval": settings.get_raw().get("holiday_carnaval") == "1",
        "extra": _extra_holidays(),
        "days": [{"date": d.isoformat(), "name": n, "weekday": timeutil.WEEKDAYS[d.weekday()],
                  "national": d in national} for d, n in sorted(all_days.items())],
    }


@router.post("/api/sys/holidays")
def add_holiday(body: HolidayIn, _: bool = Depends(require_sysadmin)):
    try:
        d = date.fromisoformat(body.date)
    except ValueError:
        raise HTTPException(400, "Data inválida.")
    key = d.strftime("%m-%d") if body.yearly else d.isoformat()
    items = [i for i in _extra_holidays() if i["date"] != key]
    items.append({"date": key, "name": " ".join(body.name.split())[:60] or "Feriado"})
    items.sort(key=lambda i: i["date"])
    _save_extra_holidays(items)
    return {"ok": True, "message": f"Feriado acrescentado: {timeutil.short_date(d)}"
                                   f"{' (todos os anos)' if body.yearly else ''}. Não há almoços nesse dia."}


@router.delete("/api/sys/holidays/{key}")
def delete_holiday(key: str, _: bool = Depends(require_sysadmin)):
    _save_extra_holidays([i for i in _extra_holidays() if i["date"] != key])
    return {"ok": True, "message": "Feriado removido."}


@router.put("/api/sys/holidays/settings")
def holiday_settings(body: HolidaySettingsIn, _: bool = Depends(require_sysadmin)):
    settings.save({"holiday_carnaval": "1" if body.carnaval else "0"})
    timeutil.invalidate_holidays(_extra_holidays(), body.carnaval)
    return {"ok": True, "message": "Terça-feira de Carnaval: " + ("sem almoços." if body.carnaval else "com almoços.")}
