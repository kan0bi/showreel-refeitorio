"""SHOWREEL REFEITORIO — API (FastAPI) + entrega da PWA."""
from __future__ import annotations

import asyncio
import base64
import html
import logging
import re
from contextlib import asynccontextmanager
from datetime import date, timedelta
from pathlib import Path

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import config, db, mailer, orderlist, pdfs, printers, security, settings, timeutil, verify
from .db import CATEGORIES, CATEGORY_LABELS, CATEGORY_LIMITS, KIND_LABELS, MEAT_KINDS, dish_label

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("refeitorio")

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    db.init()
    # Versão 2: a lista de pedidos passa a ser impressa automaticamente às 15h00 (ativado uma única vez;
    # depois disso respeita-se o que a Administração escolher).
    if settings.get_raw().get("auto_print_v2") != "1":
        settings.save({"auto_print_list": "1", "auto_print_v2": "1"})
    task = asyncio.create_task(orderlist.scheduler())
    if not config.ADMIN_PASS:
        log.warning("ADMIN_PASS não definido: o acesso da cozinha está desativado.")
    created = verify.ensure_initial()
    if created:
        log.warning("Credenciais INICIAIS de Administração: utilizador «%s» · palavra-passe «%s» "
                    "(guardadas em %s). Deixam de funcionar quando criar e confirmar a sua conta de Administração.",
                    created[0], created[1], config.DATA_DIR / verify.INITIAL_FILE_NAME)
    elif verify.initial_active():
        log.warning("Ainda não há conta de Administração confirmada: entre com as credenciais iniciais "
                    "(ver %s ou SYSADMIN_PASS no .env).", config.DATA_DIR / verify.INITIAL_FILE_NAME)
    if not settings.configured():
        log.warning("Email não configurado: os PDFs ficam guardados em %s", config.PDF_DIR)
    yield
    task.cancel()


app = FastAPI(title=config.APP_NAME, version=config.APP_VERSION, lifespan=lifespan, docs_url=None, redoc_url=None)


@app.middleware("http")
async def no_cache_api(request: Request, call_next):
    response = await call_next(request)
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(RequestValidationError)
async def validation_handler(_request: Request, exc: RequestValidationError):
    return JSONResponse(status_code=422, content={"detail": "Dados inválidos. Verifique os campos e tente novamente."})


# --------------------------------------------------------------------------- auth helpers

def _session(request: Request) -> dict | None:
    return security.read_token(request.cookies.get(security.COOKIE_NAME))


USER_FIELDS = ("u.id, u.name, u.email, u.company, u.role, u.avatar_emoji AS emoji, u.can_invite, "
               "(SELECT a.updated_at FROM user_avatars a WHERE a.user_id = u.id) AS avatar_at")


def _diner(conn, data: dict | None) -> dict | None:
    """Quem pode pedir refeições: colaboradores e também as contas de Administração (confirmadas por email)."""
    if not data or not data.get("u") or data.get("r") not in ("user", "sysadmin"):
        return None
    role_sql = ("u.role = 'user'" if data.get("r") == "user"
                else "u.role = 'sysadmin' AND u.email_verified = 1")
    row = conn.execute(f"SELECT {USER_FIELDS} FROM users u WHERE u.id = ? AND u.active = 1 AND {role_sql}",
                       (data.get("u"),)).fetchone()
    return dict(row) if row else None


def require_user(request: Request) -> dict:
    data = _session(request)
    if not data or data.get("r") not in ("user", "sysadmin") or not data.get("u"):
        raise HTTPException(401, "Sessão expirada. Inicie sessão novamente.")
    with db.session() as conn:
        user = _diner(conn, data)
    if not user:
        raise HTTPException(401, "Conta não encontrada ou desativada. Inicie sessão novamente.")
    return user


def _kitchen_account_ok(user_id: int | None) -> bool:
    """Sessões de cozinha criadas por contas da base de dados têm de continuar ativas."""
    if not user_id:
        return True  # credenciais do .env
    with db.session() as conn:
        return bool(conn.execute("SELECT 1 FROM users WHERE id = ? AND role = 'kitchen' AND active = 1 "
                                 "AND email_verified = 1", (user_id,)).fetchone())


def require_admin(request: Request) -> bool:
    """Painel da cozinha: cozinha ou Administração."""
    data = _session(request)
    if not data or data.get("r") not in ("admin", "sysadmin"):
        raise HTTPException(401, "Acesso reservado à cozinha.")
    if data.get("r") == "admin" and not _kitchen_account_ok(data.get("u")):
        raise HTTPException(401, "Conta da cozinha desativada.")
    return True


def require_sysadmin(request: Request) -> bool:
    data = _session(request)
    if not data or data.get("r") != "sysadmin" or not _sysadmin_account_ok(data.get("u")):
        raise HTTPException(401, "Acesso reservado à Administração.")
    return True


def _sysadmin_account_ok(user_id: int | None) -> bool:
    """Contas de Administração da base de dados têm de estar ativas e com o email confirmado."""
    if not user_id:
        # sessão aberta com as credenciais iniciais: só vale enquanto estas estiverem ativas
        return config.DEMO_MODE or verify.initial_active()
    with db.session() as conn:
        return bool(conn.execute("SELECT 1 FROM users WHERE id = ? AND role = 'sysadmin' AND active = 1 "
                                 "AND email_verified = 1", (user_id,)).fetchone())


def _set_session(response: Response, role: str, user_id: int | None = None) -> None:
    response.set_cookie(
        security.COOKIE_NAME, security.make_token(role, user_id),
        max_age=config.SESSION_DAYS * 86400, httponly=True, samesite="lax",
        secure=config.COOKIE_SECURE, path="/",
    )


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "?"


def _parse_date(value: str) -> date:
    try:
        return timeutil.parse_date(value)
    except ValueError:
        raise HTTPException(400, "Data inválida.")


def _deadline_message(meal: date) -> str:
    reason = timeutil.no_meal_reason(meal)
    if reason:
        return reason
    dl = timeutil.deadline_for(meal)
    return (f"O prazo para pedidos e alterações encerrou às {dl.strftime('%Hh%M')} de "
            f"{timeutil.long_date(dl.date())}. Já não é possível reservar ou alterar o almoço de "
            f"{timeutil.short_date(meal)}.")


# --------------------------------------------------------------------------- models

class RegisterIn(BaseModel):
    name: str
    email: str
    password: str
    company: str = ""


class CompanyIn(BaseModel):
    company: str


class LoginIn(BaseModel):
    email: str
    password: str


class AdminLoginIn(BaseModel):
    username: str
    password: str


class OrderIn(BaseModel):
    dish_id: int


class DishIn(BaseModel):
    id: int | None = None
    name: str
    kind: str = ""      # carne: "vermelha" ou "branca"


class MenuIn(BaseModel):
    notes: str = ""
    dishes: dict[str, list[DishIn]]


# --------------------------------------------------------------------------- sessão

@app.get("/api/session")
def get_session(request: Request):
    data = _session(request)
    today = timeutil.today()
    base = {"deadline_hour": config.ORDER_DEADLINE_HOUR, "deadline_label": config.ORDER_DEADLINE_LABEL,
            "print_label": config.AUTO_PRINT_LABEL, "version": config.APP_VERSION,
            "deadline_weekdays": config.DEADLINE_WEEKDAYS_ONLY, "companies": list(config.COMPANIES),
            "categories": [{"key": c, "label": CATEGORY_LABELS[c], "max": CATEGORY_LIMITS[c]} for c in CATEGORIES],
            "today": today.isoformat(), "next_meal_day": timeutil.next_meal_day(today).isoformat(),
            "server_time": timeutil.iso_now(),
            "demo": config.DEMO_MODE}
    if data and data.get("r") == "sysadmin" and _sysadmin_account_ok(data.get("u")):
        uid = data.get("u")
        user = {"name": "Administrador", "id": uid}
        if uid:
            with db.session() as conn:
                user = _diner(conn, data) or user
        # as contas de Administração (confirmadas) também podem pedir e confirmar refeições
        return {**base, "role": "sysadmin", "user": user, "can_order": bool(uid),
                "initial": not uid and not config.DEMO_MODE}
    if data and data.get("r") == "admin" and _kitchen_account_ok(data.get("u")):
        name = "Cozinha"
        if data.get("u"):
            with db.session() as conn:
                row = conn.execute("SELECT name FROM users WHERE id = ?", (data.get("u"),)).fetchone()
            name = row["name"] if row else name
        return {**base, "role": "admin", "user": {"name": name}}
    if data and data.get("r") == "user":
        with db.session() as conn:
            user = _diner(conn, data)
        if user:
            return {**base, "role": "user", "user": user, "can_order": True}
    return {**base, "role": None, "user": None}


@app.post("/api/auth/register")
def register(body: RegisterIn, response: Response):
    name = " ".join(body.name.split())
    email = body.email.strip().lower()
    if len(name) < 2 or len(name) > 80:
        raise HTTPException(400, "Indique o seu nome (2 a 80 caracteres).")
    if not EMAIL_RE.match(email) or len(email) > 120:
        raise HTTPException(400, "Indique um email válido.")
    if len(body.password) < 6:
        raise HTTPException(400, "A palavra-passe deve ter pelo menos 6 caracteres.")
    if body.company not in config.COMPANIES:
        raise HTTPException(400, "Escolha a empresa a que pertence: " + ", ".join(config.COMPANIES) + ".")
    with db.session() as conn:
        if conn.execute("SELECT 1 FROM users WHERE email = ?", (email,)).fetchone():
            raise HTTPException(409, "Já existe uma conta com este email. Inicie sessão.")
        cur = conn.execute(
            "INSERT INTO users (name, email, password_hash, created_at, company) VALUES (?, ?, ?, ?, ?)",
            (name, email, security.hash_password(body.password), timeutil.iso_now(), body.company),
        )
        user_id = cur.lastrowid
    _set_session(response, "user", user_id)
    return {"ok": True, "user": {"id": user_id, "name": name, "email": email, "company": body.company}}


@app.post("/api/auth/login")
def login(body: LoginIn, request: Request, response: Response):
    ip = _client_ip(request)
    if security.too_many_attempts(ip):
        raise HTTPException(429, "Demasiadas tentativas. Aguarde alguns minutos.")
    with db.session() as conn:
        user = conn.execute("SELECT * FROM users WHERE email = ?", (body.email.strip().lower(),)).fetchone()
    if not user or not security.verify_password(body.password, user["password_hash"]):
        security.register_failure(ip)
        raise HTTPException(401, "Email ou palavra-passe incorretos.")
    security.clear_failures(ip)
    if user["role"] == "kitchen":
        raise HTTPException(403, "Esta conta é da cozinha: entre em «Acesso da cozinha».")
    if not user["active"]:
        raise HTTPException(403, "Esta conta está desativada. Fale com a Administração.")
    if user["role"] == "sysadmin":
        # Administradores usam as mesmas credenciais para pedir e confirmar as suas refeições
        if not user["email_verified"]:
            return JSONResponse(status_code=403, content={
                "detail": "Ainda não confirmou o seu email. Abra o link que lhe enviámos ou peça um novo email.",
                "unverified": True, "email": user["email"]})
        _set_session(response, "sysadmin", user["id"])
        return {"ok": True, "role": "sysadmin", "user": {"id": user["id"], "name": user["name"], "email": user["email"]}}
    _set_session(response, "user", user["id"])
    return {"ok": True, "role": "user", "user": {"id": user["id"], "name": user["name"], "email": user["email"]}}


@app.post("/api/auth/admin-login")
def admin_login(body: AdminLoginIn, request: Request, response: Response):
    ip = _client_ip(request)
    if security.too_many_attempts(ip):
        raise HTTPException(429, "Demasiadas tentativas. Aguarde alguns minutos.")
    # 1) credenciais principais do .env (ADMIN_USER / ADMIN_PASS)
    if security.check_admin(body.username, body.password):
        security.clear_failures(ip)
        _set_session(response, "admin")
        return {"ok": True}
    # 2) contas de cozinha criadas na Administração e também as contas de Administração (entram com o email)
    with db.session() as conn:
        user = conn.execute("SELECT * FROM users WHERE email = ? AND role IN ('kitchen', 'sysadmin')",
                            (body.username.strip().lower(),)).fetchone()
    if user and security.verify_password(body.password, user["password_hash"]):
        security.clear_failures(ip)
        kind = "de Administração" if user["role"] == "sysadmin" else "da cozinha"
        if not user["active"]:
            raise HTTPException(403, f"Esta conta {kind} está desativada.")
        if not user["email_verified"]:
            return JSONResponse(status_code=403, content={
                "detail": f"Esta conta {kind} ainda não foi confirmada. Abra o link que enviámos para o seu email "
                          "ou peça um novo email.", "unverified": True, "email": user["email"]})
        if user["role"] == "sysadmin":
            # a Administração entra no painel da cozinha com as suas credenciais e mantém todos os acessos
            _set_session(response, "sysadmin", user["id"])
            return {"ok": True, "role": "sysadmin"}
        _set_session(response, "admin", user["id"])
        return {"ok": True, "role": "admin"}
    security.register_failure(ip)
    raise HTTPException(401, "Credenciais da cozinha incorretas.")


@app.post("/api/auth/sysadmin-login")
def sysadmin_login(body: AdminLoginIn, request: Request, response: Response):
    ip = _client_ip(request)
    if security.too_many_attempts(ip):
        raise HTTPException(429, "Demasiadas tentativas. Aguarde alguns minutos.")
    # 1) credenciais iniciais (só enquanto não houver conta de Administração confirmada por email)
    if verify.check_initial(body.username, body.password):
        security.clear_failures(ip)
        _set_session(response, "sysadmin")
        return {"ok": True}
    # 2) credenciais criadas na app (entram com o email) — só depois de confirmadas por email
    with db.session() as conn:
        user = conn.execute("SELECT * FROM users WHERE email = ? AND role = 'sysadmin'",
                            (body.username.strip().lower(),)).fetchone()
    if user and security.verify_password(body.password, user["password_hash"]):
        security.clear_failures(ip)
        if not user["active"]:
            raise HTTPException(403, "Esta conta de Administração está desativada.")
        if not user["email_verified"]:
            return JSONResponse(status_code=403, content={
                "detail": "Ainda não confirmou o seu email. Abra o link que lhe enviámos ou peça um novo email.",
                "unverified": True, "email": user["email"]})
        _set_session(response, "sysadmin", user["id"])
        return {"ok": True}
    security.register_failure(ip)
    raise HTTPException(401, "Credenciais de Administração incorretas.")


class SysRegisterIn(BaseModel):
    name: str
    email: str
    password: str


class EmailIn(BaseModel):
    email: str


@app.get("/api/auth/sysadmin-setup")
def sysadmin_setup():
    return {"can_create": verify.setup_open(), "initial_active": verify.initial_active()}


@app.post("/api/auth/sysadmin-register")
def sysadmin_register(body: SysRegisterIn, request: Request):
    """Criação das credenciais de Administração no ecrã de entrada (só enquanto não houver nenhuma confirmada)."""
    ip = _client_ip(request)
    if security.too_many_attempts(ip):
        raise HTTPException(429, "Demasiadas tentativas. Aguarde alguns minutos.")
    if not verify.setup_open():
        raise HTTPException(403, "Já existe uma conta de Administração. Peça a um administrador para criar a sua.")
    name = " ".join(body.name.split())
    email = body.email.strip().lower()
    if len(name) < 2 or len(name) > 80:
        raise HTTPException(400, "Indique o seu nome (2 a 80 caracteres).")
    if not EMAIL_RE.match(email):
        raise HTTPException(400, "Indique um email válido.")
    if len(body.password) < 8:
        raise HTTPException(400, "A palavra-passe de Administração deve ter pelo menos 8 caracteres.")
    with db.session() as conn:
        existing = conn.execute("SELECT id, role, email_verified FROM users WHERE email = ?", (email,)).fetchone()
        if existing and not (existing["role"] == "sysadmin" and not existing["email_verified"]):
            raise HTTPException(409, "Já existe uma conta com este email.")
        if existing:  # pedido anterior por confirmar: substitui
            conn.execute("UPDATE users SET name = ?, password_hash = ? WHERE id = ?",
                         (name, security.hash_password(body.password), existing["id"]))
            user_id = existing["id"]
        else:
            user_id = conn.execute(
                "INSERT INTO users (name, email, password_hash, created_at, role, email_verified) "
                "VALUES (?,?,?,?, 'sysadmin', 0)",
                (name, email, security.hash_password(body.password), timeutil.iso_now())).lastrowid
    try:
        result = verify.send(request, user_id)
    except mailer.MailError as exc:
        with db.session() as conn:
            conn.execute("DELETE FROM users WHERE id = ? AND email_verified = 0", (user_id,))
        raise HTTPException(502, f"Não foi possível enviar o email de confirmação ({exc}). "
                                 "A conta não foi criada. Configure o email (SMTP) no ficheiro .env e tente de novo.")
    return {"ok": True, **result}


@app.post("/api/auth/resend-confirmation")
def resend_confirmation(body: EmailIn, request: Request):
    ip = _client_ip(request)
    if security.too_many_attempts(ip):
        raise HTTPException(429, "Demasiadas tentativas. Aguarde alguns minutos.")
    security.register_failure(ip)  # limita reenvios repetidos
    with db.session() as conn:
        user = conn.execute("SELECT id FROM users WHERE email = ? AND role IN ('sysadmin','kitchen') "
                            "AND email_verified = 0", (body.email.strip().lower(),)).fetchone()
    generic = {"ok": True, "sent": True, "link": None,
               "message": "Se existir uma conta por confirmar com este email, enviámos um novo link de confirmação."}
    if not user:
        return generic
    try:
        result = verify.send(request, user["id"])
    except mailer.MailError as exc:
        raise HTTPException(502, str(exc))
    return {"ok": True, **result} if result.get("link") else generic


@app.get("/confirmar-email", response_class=HTMLResponse)
def confirm_email(token: str = ""):
    ok, message, role = verify.confirm(token)
    icon, title = ("✅", "Email confirmado") if ok else ("⚠️", "Não foi possível confirmar")
    href, label = (("/#/cozinha", "Ir para o painel da cozinha") if role == "kitchen"
                   else ("/#/admin", "Ir para a Administração"))
    page = f"""<!doctype html><html lang="pt-PT"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>{title} — Grupo Nova Imagem Refeitório</title>
<link rel="stylesheet" href="/static/css/styles.css"></head><body>
<header class="topbar"><div class="topbar-inner"><a class="brand" href="/" aria-label="Grupo Nova Imagem Refeitório — início"><img class="brand-logo" src="/static/img/logo-gni-claro.png" alt="Grupo Nova Imagem" width="113" height="38"></a></div>
<div class="filmstrip"></div></header>
<main class="container"><div class="auth-wrap"><div class="card center" style="margin-top:30px">
<div style="font-size:3rem">{icon}</div><h1>{title}</h1><p>{html.escape(message)}</p>
<a class="btn btn-accent btn-block" href="{href}">{label}</a></div></div></main></body></html>"""
    return HTMLResponse(page, status_code=200 if ok else 400)


@app.post("/api/auth/logout")
def logout(response: Response):
    response.delete_cookie(security.COOKIE_NAME, path="/")
    return {"ok": True}


# --------------------------------------------------------------------------- colaboradores

def _order_for(conn, user_id: int, meal_date: str) -> dict | None:
    row = conn.execute(
        "SELECT id, meal_date, dish_id, category, dish_kind AS kind, dish_name, created_at, updated_at, confirmed_at "
        "FROM orders WHERE user_id = ? AND meal_date = ?", (user_id, meal_date)).fetchone()
    return dict(row) if row else None


@app.put("/api/me/company")
def set_company(body: CompanyIn, user: dict = Depends(require_user)):
    if body.company not in config.COMPANIES:
        raise HTTPException(400, "Empresa inválida.")
    with db.session() as conn:
        conn.execute("UPDATE users SET company = ? WHERE id = ?", (body.company, user["id"]))
    return {"ok": True, "message": f"Empresa guardada: {body.company}."}


# --------------------------------------------------------------------------- perfil: fotografia e emoji

class AvatarIn(BaseModel):
    image: str          # "data:image/jpeg;base64,..." (a app reduz a imagem antes de enviar)


class EmojiIn(BaseModel):
    emoji: str = ""


AVATAR_MAX_BYTES = 400 * 1024
_IMAGE_TYPES = ((b"\xff\xd8\xff", "image/jpeg"), (b"\x89PNG\r\n\x1a\n", "image/png"), (b"GIF87a", "image/gif"),
                (b"GIF89a", "image/gif"))


def _image_type(data: bytes) -> str | None:
    for magic, mime in _IMAGE_TYPES:
        if data.startswith(magic):
            return mime
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


@app.put("/api/me/avatar")
def set_avatar(body: AvatarIn, user: dict = Depends(require_user)):
    raw = body.image.split(",", 1)[1] if body.image.startswith("data:") else body.image
    try:
        data = base64.b64decode(raw, validate=True)
    except (ValueError, base64.binascii.Error):
        raise HTTPException(400, "Imagem inválida.")
    if len(data) > AVATAR_MAX_BYTES:
        raise HTTPException(400, "A imagem é demasiado grande (máximo 400 KB).")
    mime = _image_type(data)
    if not mime:
        raise HTTPException(400, "Formato não suportado. Use uma fotografia JPG, PNG, WEBP ou GIF.")
    now_iso = timeutil.iso_now()
    with db.session() as conn:
        conn.execute("INSERT INTO user_avatars (user_id, mime, data, updated_at) VALUES (?,?,?,?) "
                     "ON CONFLICT(user_id) DO UPDATE SET mime = excluded.mime, data = excluded.data, "
                     "updated_at = excluded.updated_at", (user["id"], mime, data, now_iso))
    return {"ok": True, "avatar_at": now_iso, "message": "Fotografia de perfil guardada."}


@app.delete("/api/me/avatar")
def delete_avatar(user: dict = Depends(require_user)):
    with db.session() as conn:
        conn.execute("DELETE FROM user_avatars WHERE user_id = ?", (user["id"],))
    return {"ok": True, "message": "Fotografia removida."}


@app.put("/api/me/emoji")
def set_emoji(body: EmojiIn, user: dict = Depends(require_user)):
    emoji = body.emoji.strip()
    if len(emoji) > 16 or any(ch.isascii() and (ch.isalnum() or ch in "<>&\"'") for ch in emoji):
        raise HTTPException(400, "Escolha um emoji (sem letras nem números).")
    with db.session() as conn:
        conn.execute("UPDATE users SET avatar_emoji = ? WHERE id = ?", (emoji, user["id"]))
    return {"ok": True, "emoji": emoji, "message": "Emoji guardado." if emoji else "Emoji removido."}


@app.get("/avatar/{user_id}")
def avatar(user_id: int, request: Request):
    """Fotografia de perfil (só para quem tem sessão iniciada)."""
    if not _session(request):
        raise HTTPException(401, "Inicie sessão.")
    with db.session() as conn:
        row = conn.execute("SELECT mime, data FROM user_avatars WHERE user_id = ?", (user_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Sem fotografia.")
    return Response(bytes(row["data"]), media_type=row["mime"],
                    headers={"Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff"})


@app.get("/api/me/overview")
def overview(user: dict = Depends(require_user)):
    today = timeutil.today()
    now = timeutil.now()
    with db.session() as conn:
        today_order = _order_for(conn, user["id"], today.isoformat())
        rows = conn.execute(
            "SELECT meal_date FROM menus WHERE meal_date > ? ORDER BY meal_date LIMIT 7",
            (today.isoformat(),)).fetchall()
        upcoming = []
        for r in rows:
            meal = date.fromisoformat(r["meal_date"])
            dl = timeutil.deadline_for(meal)
            upcoming.append({
                "menu": db.menu_with_dishes(conn, r["meal_date"]),
                "meal_date": r["meal_date"],
                "long_date": timeutil.long_date(meal),
                "deadline": dl.isoformat(timespec="minutes"),
                "deadline_label": f"{timeutil.WEEKDAYS[dl.weekday()]}, {dl.strftime('%d/%m')} às {dl.strftime('%Hh%M')}",
                "open": timeutil.orders_open(meal, now),
                "closed_message": None if timeutil.orders_open(meal, now) else _deadline_message(meal),
                "my_order": _order_for(conn, user["id"], r["meal_date"]),
                "my_guests": _guests_for(conn, user["id"], r["meal_date"]),
            })
        today_guests = _guests_for(conn, user["id"], today.isoformat())
        today_menu = bool(conn.execute("SELECT 1 FROM menus WHERE meal_date = ?", (today.isoformat(),)).fetchone())
    nxt = timeutil.next_meal_day(today)
    return {
        "user": user,
        "server_time": now.isoformat(timespec="seconds"),
        "today": today.isoformat(),
        "today_long": timeutil.long_date(today),
        "today_meal_day": timeutil.is_meal_day(today),
        "today_no_meal": timeutil.no_meal_reason(today),
        "today_order": today_order,
        "today_guests": today_guests,
        # sem reserva, num dia com almoço e ementa: pode confirmar «Sem escolha»
        "today_no_choice": bool(not today_order and today_menu and timeutil.is_meal_day(today)),
        # próximo dia com almoço (salta fins de semana e feriados)
        "tomorrow": nxt.isoformat(),
        "tomorrow_long": timeutil.long_date(nxt),
        "tomorrow_published": any(u["meal_date"] == nxt.isoformat() for u in upcoming),
        "upcoming": upcoming,
    }


# --------------------------------------------------------------------------- convites (almoço para convidados)

GUESTS_PER_DAY = 10


class GuestIn(BaseModel):
    meal_date: str
    guest_name: str
    dish_id: int | None = None  # no próprio dia não se escolhe: fica «Sem escolha»
    company: str = ""          # uma de config.COMPANIES (vazio = a de quem convida)


class GuestUpdateIn(BaseModel):
    guest_name: str | None = None
    dish_id: int | None = None
    company: str | None = None


def _guest_company(company: str, host: dict) -> str:
    company = (company or "").strip()
    if not company:
        return host.get("company") or ""
    if company not in config.COMPANIES:
        raise HTTPException(400, "Escolha uma empresa da lista: " + ", ".join(config.COMPANIES) + ".")
    return company


def _guests_for(conn, host_id: int, meal_date: str) -> list[dict]:
    rows = conn.execute(
        "SELECT id, meal_date, guest_name, company, dish_id, category, dish_kind AS kind, dish_name, created_at, "
        "updated_at, confirmed_at FROM guest_orders WHERE host_user_id = ? AND meal_date = ? ORDER BY id",
        (host_id, meal_date)).fetchall()
    return [{**dict(r), "label": dish_label(r["category"], r["kind"])} for r in rows]


def require_inviter(user: dict = Depends(require_user)) -> dict:
    if not user.get("can_invite"):
        raise HTTPException(403, "A sua conta não tem os convites ativos. Peça à Administração para os ativar.")
    return user


def _clean_guest_name(name: str) -> str:
    name = " ".join((name or "").split())
    if len(name) < 2:
        raise HTTPException(400, "Indique o nome do convidado.")
    return name[:80]


def _guest_window(meal: date) -> str:
    """«normal» dentro do prazo das reservas; «hoje» para os convites do próprio dia (até às 14h30,
    «Sem escolha»). Fora disso, recusa."""
    if timeutil.orders_open(meal):
        return "normal"
    if timeutil.same_day_guests_open(meal):
        return "hoje"
    if meal == timeutil.today() and timeutil.is_meal_day(meal):
        raise HTTPException(403, f"Os convites de hoje só podem ser feitos ou alterados até às {config.SAME_DAY_GUESTS_LABEL}.")
    raise HTTPException(403, _deadline_message(meal))


NO_CHOICE_DISH = {"id": None, "category": db.NO_CHOICE, "kind": "", "name": db.NO_CHOICE_LABEL}


def _guest_dish(conn, meal: date, dish_id: int | None):
    window = _guest_window(meal)
    menu = conn.execute("SELECT id FROM menus WHERE meal_date = ?", (meal.isoformat(),)).fetchone()
    if not menu:
        raise HTTPException(404, "Ainda não há ementa publicada para este dia.")
    if window == "hoje":
        return NO_CHOICE_DISH  # no próprio dia fica com o que houver disponível na cozinha
    if not dish_id:
        raise HTTPException(400, "Escolha o prato do convidado.")
    dish = conn.execute("SELECT id, category, kind, name FROM dishes WHERE id = ? AND menu_id = ?",
                        (dish_id, menu["id"])).fetchone()
    if not dish:
        raise HTTPException(400, "Prato inválido para este dia.")
    return dish


@app.get("/api/me/guests")
def my_guests(user: dict = Depends(require_inviter)):
    """Separador «Convites»: próximos dias com ementa (para convidar) e o histórico de convidados."""
    today = timeutil.today()
    now = timeutil.now()
    with db.session() as conn:
        rows = conn.execute("SELECT meal_date FROM menus WHERE meal_date >= ? ORDER BY meal_date LIMIT 8",
                            (today.isoformat(),)).fetchall()
        upcoming = []
        for r in rows:
            meal = date.fromisoformat(r["meal_date"])
            if not timeutil.is_meal_day(meal):
                continue
            same_day = meal == today
            if same_day:
                # hoje: convites até às 14h30, «Sem escolha» (o que houver disponível na cozinha)
                is_open = timeutil.same_day_guests_open(meal, now)
                deadline_label = f"hoje às {config.SAME_DAY_GUESTS_LABEL}"
                closed = None if is_open else f"Os convites de hoje encerraram às {config.SAME_DAY_GUESTS_LABEL}."
            else:
                is_open = timeutil.orders_open(meal, now)
                dl = timeutil.deadline_for(meal)
                deadline_label = f"{timeutil.WEEKDAYS[dl.weekday()]}, {dl.strftime('%d/%m')} às {dl.strftime('%Hh%M')}"
                closed = None if is_open else _deadline_message(meal)
            upcoming.append({
                "meal_date": r["meal_date"], "long_date": timeutil.long_date(meal), "same_day": same_day,
                "deadline_label": deadline_label,
                "open": is_open, "closed_message": closed,
                "menu": db.menu_with_dishes(conn, r["meal_date"]),
                "guests": _guests_for(conn, user["id"], r["meal_date"]),
            })
        # registo completo da conta (próximos e anteriores), do mais recente para o mais antigo
        history = conn.execute(
            "SELECT id, meal_date, guest_name, company, category, dish_kind AS kind, dish_name, confirmed_at FROM guest_orders "
            "WHERE host_user_id = ? ORDER BY meal_date DESC, id LIMIT 200", (user["id"],)).fetchall()
        total = conn.execute("SELECT COUNT(*) FROM guest_orders WHERE host_user_id = ?", (user["id"],)).fetchone()[0]
        dinners = _dinner_days(conn, user["id"], today, now)
        dinner_history = conn.execute(
            "SELECT id, meal_date, guest_name, company FROM guest_dinners WHERE host_user_id = ? "
            "ORDER BY meal_date DESC, id LIMIT 200", (user["id"],)).fetchall()
        dinner_total = conn.execute("SELECT COUNT(*) FROM guest_dinners WHERE host_user_id = ?", (user["id"],)).fetchone()[0]
    return {"upcoming": upcoming, "per_day": GUESTS_PER_DAY, "total": total, "companies": list(config.COMPANIES),
            "same_day_label": config.SAME_DAY_GUESTS_LABEL,
            "my_company": user.get("company") or "",
            "history": [{**dict(h), "label": dish_label(h["category"], h["kind"]),
                         "long_date": timeutil.long_date(date.fromisoformat(h["meal_date"]))} for h in history],
            "dinners": dinners, "dinner_label": config.DINNER_GUESTS_LABEL, "dinner_total": dinner_total,
            "dinner_history": [dict(h) for h in dinner_history]}


# --- Jantares de convidados: sem escolha de prato, até às 14h30 do próprio dia (dias úteis sem feriado)
DINNER_DAYS_AHEAD = 6


def _dinners_for(conn, host_id: int, meal_date: str) -> list[dict]:
    rows = conn.execute("SELECT id, meal_date, guest_name, company, created_at FROM guest_dinners "
                        "WHERE host_user_id = ? AND meal_date = ? ORDER BY id", (host_id, meal_date)).fetchall()
    return [dict(r) for r in rows]


def _dinner_days(conn, host_id: int, today: date, now) -> list[dict]:
    days, d = [], today
    while len(days) < DINNER_DAYS_AHEAD:
        if timeutil.is_meal_day(d):
            is_open = timeutil.dinner_guests_open(d, now)
            if is_open or d == today:
                days.append({
                    "meal_date": d.isoformat(), "long_date": timeutil.long_date(d), "same_day": d == today,
                    "open": is_open,
                    "deadline_label": f"{'hoje' if d == today else timeutil.short_date(d)} às {config.DINNER_GUESTS_LABEL}",
                    "closed_message": None if is_open else f"Os jantares de hoje encerraram às {config.DINNER_GUESTS_LABEL}.",
                    "guests": _dinners_for(conn, host_id, d.isoformat()),
                })
        d += timedelta(days=1)
    return days


def _dinner_window(meal: date) -> None:
    if not timeutil.is_meal_day(meal):
        raise HTTPException(400, f"{timeutil.no_meal_reason(meal)} Não há jantares nesse dia.")
    if not timeutil.dinner_guests_open(meal):
        raise HTTPException(403, f"Os jantares deste dia só podiam ser marcados ou alterados até às "
                                 f"{config.DINNER_GUESTS_LABEL} desse dia.")


class DinnerIn(BaseModel):
    meal_date: str
    guest_name: str
    company: str = ""


class DinnerUpdate(BaseModel):
    guest_name: str | None = None
    company: str | None = None


@app.post("/api/guests/jantar")
def add_dinner_guest(body: DinnerIn, user: dict = Depends(require_inviter)):
    meal = _parse_date(body.meal_date)
    _dinner_window(meal)
    name = _clean_guest_name(body.guest_name)
    company = _guest_company(body.company, user)
    now_iso = timeutil.iso_now()
    with db.session() as conn:
        n = conn.execute("SELECT COUNT(*) FROM guest_dinners WHERE host_user_id = ? AND meal_date = ?",
                         (user["id"], meal.isoformat())).fetchone()[0]
        if n >= GUESTS_PER_DAY:
            raise HTTPException(400, f"Máximo de {GUESTS_PER_DAY} convidados para jantar por dia.")
        gid = conn.execute("INSERT INTO guest_dinners (host_user_id, meal_date, guest_name, company, created_at, updated_at) "
                           "VALUES (?,?,?,?,?,?)", (user["id"], meal.isoformat(), name, company, now_iso, now_iso)).lastrowid
        guests = _dinners_for(conn, user["id"], meal.isoformat())
    log.info("Jantar de convidado %s marcado por %s para %s", name, user["email"], meal.isoformat())
    return {"ok": True, "id": gid, "guests": guests,
            "message": f"Jantar marcado para {name} ({company or 'sem empresa'}) em {timeutil.short_date(meal)}, "
                       "sem escolha: fica com o que houver disponível na cozinha."}


@app.put("/api/guests/jantar/{guest_id}")
def update_dinner_guest(guest_id: int, body: DinnerUpdate, user: dict = Depends(require_inviter)):
    with db.session() as conn:
        g = conn.execute("SELECT * FROM guest_dinners WHERE id = ? AND host_user_id = ?", (guest_id, user["id"])).fetchone()
        if not g:
            raise HTTPException(404, "Jantar não encontrado.")
        _dinner_window(date.fromisoformat(g["meal_date"]))
        name = _clean_guest_name(body.guest_name) if body.guest_name is not None else g["guest_name"]
        company = _guest_company(body.company, user) if body.company is not None else g["company"]
        conn.execute("UPDATE guest_dinners SET guest_name = ?, company = ?, updated_at = ? WHERE id = ?",
                     (name, company, timeutil.iso_now(), guest_id))
        guests = _dinners_for(conn, user["id"], g["meal_date"])
    return {"ok": True, "guests": guests, "message": f"Jantar de {name} atualizado."}


@app.delete("/api/guests/jantar/{guest_id}")
def delete_dinner_guest(guest_id: int, user: dict = Depends(require_inviter)):
    with db.session() as conn:
        g = conn.execute("SELECT * FROM guest_dinners WHERE id = ? AND host_user_id = ?", (guest_id, user["id"])).fetchone()
        if not g:
            raise HTTPException(404, "Jantar não encontrado.")
        _dinner_window(date.fromisoformat(g["meal_date"]))
        conn.execute("DELETE FROM guest_dinners WHERE id = ?", (guest_id,))
        guests = _dinners_for(conn, user["id"], g["meal_date"])
    return {"ok": True, "guests": guests, "message": f"Jantar de {g['guest_name']} anulado."}


@app.post("/api/guests")
def add_guest(body: GuestIn, user: dict = Depends(require_inviter)):
    meal = _parse_date(body.meal_date)
    name = _clean_guest_name(body.guest_name)
    company = _guest_company(body.company, user)
    now_iso = timeutil.iso_now()
    with db.session() as conn:
        dish = _guest_dish(conn, meal, body.dish_id)
        n = conn.execute("SELECT COUNT(*) FROM guest_orders WHERE host_user_id = ? AND meal_date = ?",
                         (user["id"], meal.isoformat())).fetchone()[0]
        if n >= GUESTS_PER_DAY:
            raise HTTPException(400, f"Máximo de {GUESTS_PER_DAY} convidados por dia.")
        same_day = dish["category"] == db.NO_CHOICE
        gid = conn.execute(
            "INSERT INTO guest_orders (host_user_id, meal_date, guest_name, company, dish_id, category, dish_kind, "
            "dish_name, created_at, updated_at, confirmed_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (user["id"], meal.isoformat(), name, company, dish["id"], dish["category"], dish["kind"], dish["name"],
             now_iso, now_iso, now_iso if same_day else None)).lastrowid
        guests = _guests_for(conn, user["id"], meal.isoformat())
    log.info("Convidado %s acrescentado por %s para %s%s", name, user["email"], meal.isoformat(),
             " (hoje, sem escolha)" if same_day else "")
    if same_day:
        msg = (f"{name} ({company or 'sem empresa'}) convidado(a) para o almoço de hoje, sem escolha: "
               "fica com o que houver disponível na cozinha.")
    else:
        msg = (f"{name} ({company or 'sem empresa'}) convidado(a) para o almoço de "
               f"{timeutil.short_date(meal)}: {dish['name']}.")
    return {"ok": True, "id": gid, "guests": guests, "message": msg}


@app.put("/api/guests/{guest_id}")
def update_guest(guest_id: int, body: GuestUpdateIn, user: dict = Depends(require_inviter)):
    with db.session() as conn:
        g = conn.execute("SELECT * FROM guest_orders WHERE id = ? AND host_user_id = ?", (guest_id, user["id"])).fetchone()
        if not g:
            raise HTTPException(404, "Convidado não encontrado.")
        meal = date.fromisoformat(g["meal_date"])
        window = _guest_window(meal)
        if window == "hoje" and body.dish_id is not None:
            raise HTTPException(400, "Os convidados de hoje ficam sem escolha: com o que houver disponível na cozinha.")
        name = _clean_guest_name(body.guest_name) if body.guest_name is not None else g["guest_name"]
        company = _guest_company(body.company, user) if body.company is not None else g["company"]
        dish = _guest_dish(conn, meal, body.dish_id) if body.dish_id is not None else None
        conn.execute("UPDATE guest_orders SET guest_name = ?, company = ?, dish_id = ?, category = ?, dish_kind = ?, "
                     "dish_name = ?, updated_at = ? WHERE id = ?",
                     (name, company, dish["id"] if dish else g["dish_id"], dish["category"] if dish else g["category"],
                      dish["kind"] if dish else g["dish_kind"], dish["name"] if dish else g["dish_name"],
                      timeutil.iso_now(), guest_id))
        guests = _guests_for(conn, user["id"], g["meal_date"])
    return {"ok": True, "guests": guests, "message": "Convidado atualizado."}


@app.delete("/api/guests/{guest_id}")
def delete_guest(guest_id: int, user: dict = Depends(require_inviter)):
    with db.session() as conn:
        g = conn.execute("SELECT * FROM guest_orders WHERE id = ? AND host_user_id = ?", (guest_id, user["id"])).fetchone()
        if not g:
            raise HTTPException(404, "Convidado não encontrado.")
        meal = date.fromisoformat(g["meal_date"])
        _guest_window(meal)
        conn.execute("DELETE FROM guest_orders WHERE id = ?", (guest_id,))
        guests = _guests_for(conn, user["id"], g["meal_date"])
    return {"ok": True, "guests": guests, "message": f"Convite de {g['guest_name']} anulado."}


def _full_order(conn, order_id: int) -> dict | None:
    row = conn.execute(
        """SELECT o.*, o.dish_kind AS kind, u.name AS user_name, u.email AS user_email, u.company AS company
             FROM orders o JOIN users u ON u.id = o.user_id WHERE o.id = ?""", (order_id,)).fetchone()
    return dict(row) if row else None


def _store_pdf(sub: str, filename: str, data: bytes) -> Path:
    folder = config.PDF_DIR / sub
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / filename
    path.write_bytes(data)
    return path


def process_order_email(order_id: int, action: str) -> None:
    """Gera o PDF do pedido, guarda-o e envia-o à cozinha. Corre logo após o pedido."""
    with db.session() as conn:
        order = _full_order(conn, order_id)
    if not order:
        return
    data = pdfs.order_pdf(order, action)
    stamp = timeutil.now().strftime("%Y%m%d-%H%M%S")
    filename = f"pedido-{order['meal_date']}-{order['id']}-{stamp}.pdf"
    _store_pdf(f"pedidos/{order['meal_date']}", filename, data)
    status, error = "enviado", ""
    if not settings.configured("orders"):
        status, error = "nao_configurado", "Email não configurado (PDF guardado no servidor)."
    else:
        meal = date.fromisoformat(order["meal_date"])
        try:
            mailer.send(
                subject=f"[Refeitório] {action}: {order['user_name']} — {timeutil.short_date(meal)} — "
                        f"{dish_label(order['category'], order.get('kind', ''))}",
                body=(f"{action}\n\n"
                      f"Nome: {order['user_name']} <{order['user_email']}>\n"
                      f"Empresa: {order.get('company') or '—'}\n"
                      f"Data da refeição: {timeutil.long_date(meal)}\n"
                      f"Categoria: {dish_label(order['category'], order.get('kind', ''))}\n"
                      f"Prato: {order['dish_name']}\n"
                      f"Hora do registo: {timeutil.fmt_datetime(order['updated_at'])}\n\n"
                      "Segue em anexo o comprovativo em PDF.\n— Grupo Nova Imagem Refeitório"),
                attachments=[(filename, data)],
            )
        except mailer.MailError as exc:
            status, error = "erro", str(exc)
            log.error("Pedido %s: %s", order_id, exc)
    with db.session() as conn:
        conn.execute("UPDATE orders SET email_status = ?, email_error = ? WHERE id = ?", (status, error, order_id))


def send_cancel_email(name: str, email: str, meal_date: str, category: str, dish: str, kind: str = "") -> None:
    if not settings.configured("orders"):
        return
    meal = date.fromisoformat(meal_date)
    try:
        mailer.send(
            subject=f"[Refeitório] Pedido cancelado: {name} — {timeutil.short_date(meal)}",
            body=(f"Pedido cancelado pelo colaborador.\n\nNome: {name} <{email}>\n"
                  f"Data da refeição: {timeutil.long_date(meal)}\n"
                  f"Prato anulado: {dish_label(category, kind)} — {dish}\n"
                  f"Hora do cancelamento: {timeutil.now().strftime('%d/%m/%Y %H:%M:%S')}\n\n— Grupo Nova Imagem Refeitório"),
        )
    except mailer.MailError as exc:
        log.error("Cancelamento %s/%s: %s", email, meal_date, exc)


@app.put("/api/orders/{meal_date}")
def place_order(meal_date: str, body: OrderIn, background: BackgroundTasks,
                user: dict = Depends(require_user)):
    meal = _parse_date(meal_date)
    if not timeutil.orders_open(meal):
        raise HTTPException(403, _deadline_message(meal))
    now_iso = timeutil.iso_now()
    with db.session() as conn:
        menu = db.menu_with_dishes(conn, meal.isoformat())
        if not menu:
            raise HTTPException(404, "Ainda não existe ementa publicada para este dia.")
        dish = conn.execute("SELECT id, category, kind, name FROM dishes WHERE id = ? AND menu_id = ?",
                            (body.dish_id, menu["id"])).fetchone()
        if not dish:
            raise HTTPException(400, "O prato escolhido já não está disponível. Atualize a página.")
        existing = _order_for(conn, user["id"], meal.isoformat())
        if existing and existing["dish_id"] == dish["id"]:
            return {"ok": True, "changed": False, "order": existing,
                    "message": "Este prato já estava reservado."}
        if existing:
            conn.execute(
                "UPDATE orders SET dish_id=?, category=?, dish_kind=?, dish_name=?, updated_at=?, "
                "email_status='a_enviar', email_error='' WHERE id=?",
                (dish["id"], dish["category"], dish["kind"], dish["name"], now_iso, existing["id"]))
            order_id, action = existing["id"], "Alteração de pedido"
        else:
            cur = conn.execute(
                "INSERT INTO orders (user_id, meal_date, dish_id, category, dish_kind, dish_name, created_at, "
                "updated_at, email_status) VALUES (?,?,?,?,?,?,?,?, 'a_enviar')",
                (user["id"], meal.isoformat(), dish["id"], dish["category"], dish["kind"], dish["name"], now_iso, now_iso))
            order_id, action = cur.lastrowid, "Novo pedido"
        order = _order_for(conn, user["id"], meal.isoformat())
    background.add_task(process_order_email, order_id, action)
    return {"ok": True, "changed": True, "order": order,
            "message": "Pedido registado! A cozinha vai receber o comprovativo em PDF por email."}


@app.delete("/api/orders/{meal_date}")
def cancel_order(meal_date: str, background: BackgroundTasks, user: dict = Depends(require_user)):
    meal = _parse_date(meal_date)
    if not timeutil.orders_open(meal):
        raise HTTPException(403, _deadline_message(meal))
    with db.session() as conn:
        existing = _order_for(conn, user["id"], meal.isoformat())
        if not existing:
            raise HTTPException(404, "Não existe reserva para este dia.")
        conn.execute("DELETE FROM orders WHERE id = ?", (existing["id"],))
    background.add_task(send_cancel_email, user["name"], user["email"], meal.isoformat(),
                        existing["category"], existing["dish_name"], existing["kind"])
    return {"ok": True, "message": "Reserva cancelada. A cozinha foi informada."}


@app.post("/api/checkin")
def checkin(user: dict = Depends(require_user)):
    today = timeutil.today().isoformat()
    now_iso = timeutil.iso_now()
    with db.session() as conn:
        order = _order_for(conn, user["id"], today)
        guests = conn.execute("SELECT COUNT(*) FROM guest_orders WHERE host_user_id = ? AND meal_date = ?",
                              (user["id"], today)).fetchone()[0]
        if not order and not guests:
            raise HTTPException(404, "Não tem reserva de almoço para hoje.")
        if order and not order["confirmed_at"]:
            conn.execute("UPDATE orders SET confirmed_at = ? WHERE id = ?", (now_iso, order["id"]))
            order = _order_for(conn, user["id"], today)
        # os convidados de hoje ficam confirmados com quem os convidou
        conn.execute("UPDATE guest_orders SET confirmed_at = ? WHERE host_user_id = ? AND meal_date = ? "
                     "AND confirmed_at IS NULL", (now_iso, user["id"], today))
    message = "Almoço confirmado. Bom apetite!" if order else "Almoço dos convidados confirmado."
    if order and guests:
        message = f"Almoço confirmado, com {guests} convidado{'s' if guests > 1 else ''}. Bom apetite!"
    return {"ok": True, "order": order, "guests": guests, "message": message}


@app.post("/api/checkin/sem-escolha")
def checkin_no_choice(user: dict = Depends(require_user)):
    """Quem não reservou até ao prazo pode confirmar o almoço no próprio dia, «Sem escolha»:
    fica sujeito aos pratos que houver disponíveis na cozinha."""
    today = timeutil.today()
    now_iso = timeutil.iso_now()
    if not timeutil.is_meal_day(today):
        raise HTTPException(400, f"{timeutil.no_meal_reason(today)} Não há almoços hoje.")
    with db.session() as conn:
        if not conn.execute("SELECT 1 FROM menus WHERE meal_date = ?", (today.isoformat(),)).fetchone():
            raise HTTPException(400, "A cozinha ainda não publicou a ementa de hoje.")
        if _order_for(conn, user["id"], today.isoformat()):
            raise HTTPException(409, "Já tem almoço para hoje.")
        conn.execute(
            "INSERT INTO orders (user_id, meal_date, dish_id, category, dish_kind, dish_name, created_at, updated_at, "
            "confirmed_at, email_status) VALUES (?,?,NULL,?,'',?,?,?,?, 'sem_email')",
            (user["id"], today.isoformat(), db.NO_CHOICE, db.NO_CHOICE_LABEL, now_iso, now_iso, now_iso))
        order = _order_for(conn, user["id"], today.isoformat())
        # convidados de hoje (se houver) ficam confirmados com quem os convidou
        conn.execute("UPDATE guest_orders SET confirmed_at = ? WHERE host_user_id = ? AND meal_date = ? "
                     "AND confirmed_at IS NULL", (now_iso, user["id"], today.isoformat()))
    log.info("Almoço «Sem escolha» confirmado: %s (%s).", user["name"], today.isoformat())
    return {"ok": True, "order": order,
            "message": "Almoço confirmado sem escolha: fica com o que houver disponível. Bom apetite!"}


@app.get("/api/me/orders/{meal_date}/pdf")
def my_order_pdf(meal_date: str, user: dict = Depends(require_user)):
    meal = _parse_date(meal_date)
    with db.session() as conn:
        order = _order_for(conn, user["id"], meal.isoformat())
        if not order:
            raise HTTPException(404, "Não existe reserva para este dia.")
        full = _full_order(conn, order["id"])
    data = pdfs.order_pdf(full, "Comprovativo de pedido")
    return Response(data, media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="pedido-{meal.isoformat()}.pdf"'})


# --------------------------------------------------------------------------- cozinha

@app.get("/api/admin/status")
def admin_status(_: bool = Depends(require_admin)):
    with db.session() as conn:
        users = conn.execute("SELECT COUNT(*) FROM users WHERE role = 'user'").fetchone()[0]
    return {
        "smtp_configured": settings.configured(),
        "smtp_host": settings.mail().host,
        "kitchen_email": ", ".join(settings.recipients("orders")),
        "deadline_hour": config.ORDER_DEADLINE_HOUR,
        "deadline_label": config.ORDER_DEADLINE_LABEL,
        "deadline_weekdays": config.DEADLINE_WEEKDAYS_ONLY,
        "auto_orders_list": config.AUTO_ORDERS_LIST,
        "timezone": config.TIMEZONE,
        "users": users,
        "today": timeutil.today().isoformat(),
        "tomorrow": timeutil.next_meal_day().isoformat(),
        "auto_print_list": orderlist.auto_print_enabled(),
        "auto_print_color": "cor" if orderlist.auto_print_color() else "pb",
        "print_label": config.AUTO_PRINT_LABEL,
        "printers": len(printers.list_saved()),
        "version": config.APP_VERSION,
        "server_time": timeutil.iso_now(),
    }


@app.get("/api/admin/menus")
def admin_menus(_: bool = Depends(require_admin)):
    since = (timeutil.today() - timedelta(days=30)).isoformat()
    with db.session() as conn:
        rows = conn.execute(
            """SELECT m.meal_date,
                      (SELECT COUNT(*) FROM orders o WHERE o.meal_date = m.meal_date)
                      + (SELECT COUNT(*) FROM guest_orders g WHERE g.meal_date = m.meal_date) AS orders
                 FROM menus m WHERE m.meal_date >= ? ORDER BY m.meal_date DESC""", (since,)).fetchall()
        result = []
        for r in rows:
            menu = db.menu_with_dishes(conn, r["meal_date"])
            meal = date.fromisoformat(r["meal_date"])
            result.append({**menu, "orders": r["orders"], "long_date": timeutil.long_date(meal),
                           "open": timeutil.orders_open(meal)})
    return {"menus": result}


@app.get("/api/admin/menus/{meal_date}")
def admin_menu(meal_date: str, _: bool = Depends(require_admin)):
    meal = _parse_date(meal_date)
    with db.session() as conn:
        menu = db.menu_with_dishes(conn, meal.isoformat())
        count = db.meals_count(conn, "meal_date = ?", (meal.isoformat(),))
    return {"menu": menu, "orders": count, "long_date": timeutil.long_date(meal),
            "open": timeutil.orders_open(meal), "meal_day": timeutil.is_meal_day(meal),
            "no_meal_reason": timeutil.no_meal_reason(meal),
            "next_meal_day": timeutil.next_meal_day(meal - timedelta(days=1)).isoformat()}


@app.put("/api/admin/menus/{meal_date}")
def save_menu(meal_date: str, body: MenuIn, _: bool = Depends(require_admin)):
    meal = _parse_date(meal_date)
    if meal < timeutil.today():
        raise HTTPException(400, "Não é possível alterar ementas de dias passados.")
    if not timeutil.is_meal_day(meal):
        raise HTTPException(400, timeutil.no_meal_reason(meal) + " As ementas são só de segunda a sexta-feira, "
                                 "exceto feriados.")
    cleaned: dict[str, list[DishIn]] = {}
    for cat in CATEGORIES:
        items = [DishIn(id=d.id, name=" ".join(d.name.split()), kind=d.kind if cat == "carne" else "")
                 for d in body.dishes.get(cat, [])]
        items = [d for d in items if d.name]
        if cat == "carne":
            # 1 prato de carne vermelha + 1 de carne branca (pratos sem tipo ficam nos espaços livres, por ordem)
            free = [k for k in MEAT_KINDS if k not in {d.kind for d in items}]
            for d in items:
                if d.kind not in MEAT_KINDS:
                    d.kind = free.pop(0) if free else ""
            for k in MEAT_KINDS:
                if sum(1 for d in items if d.kind == k) > 1:
                    raise HTTPException(400, f"Só pode haver 1 prato de {KIND_LABELS[k].lower()}.")
            if len(items) > len(MEAT_KINDS) or any(not d.kind for d in items):
                raise HTTPException(400, "A carne tem no máximo 2 pratos: 1 de carne vermelha e 1 de carne branca.")
        if not items:
            raise HTTPException(400, f"A categoria {CATEGORY_LABELS[cat]} é obrigatória: indique pelo menos um prato.")
        limit = CATEGORY_LIMITS[cat]
        if len(items) > limit:
            raise HTTPException(400, f"A categoria {CATEGORY_LABELS[cat]} tem no máximo {limit} "
                                     f"prato{'s' if limit > 1 else ''}.")
        if any(len(d.name) > 120 for d in items):
            raise HTTPException(400, "O nome de cada prato pode ter no máximo 120 caracteres.")
        cleaned[cat] = items
    now_iso = timeutil.iso_now()
    removed_with_orders = 0
    with db.session() as conn:
        menu = conn.execute("SELECT id FROM menus WHERE meal_date = ?", (meal.isoformat(),)).fetchone()
        if menu:
            menu_id = menu["id"]
            conn.execute("UPDATE menus SET notes = ?, updated_at = ? WHERE id = ?",
                         (body.notes.strip()[:300], now_iso, menu_id))
        else:
            menu_id = conn.execute(
                "INSERT INTO menus (meal_date, notes, created_at, updated_at) VALUES (?,?,?,?)",
                (meal.isoformat(), body.notes.strip()[:300], now_iso, now_iso)).lastrowid
        existing = {r["id"]: dict(r) for r in conn.execute(
            "SELECT id, category, name FROM dishes WHERE menu_id = ?", (menu_id,)).fetchall()}
        kept: set[int] = set()
        for cat, items in cleaned.items():
            for pos, d in enumerate(items):
                if d.id and d.id in existing and existing[d.id]["category"] == cat:
                    kept.add(d.id)
                    conn.execute("UPDATE dishes SET name = ?, kind = ?, position = ? WHERE id = ?",
                                 (d.name, d.kind, pos, d.id))
                    # correções ao nome/tipo do prato refletem-se nas reservas existentes
                    conn.execute("UPDATE orders SET dish_name = ?, dish_kind = ? WHERE dish_id = ?", (d.name, d.kind, d.id))
                    conn.execute("UPDATE guest_orders SET dish_name = ?, dish_kind = ? WHERE dish_id = ?",
                                 (d.name, d.kind, d.id))
                else:
                    conn.execute("INSERT INTO dishes (menu_id, category, kind, name, position) VALUES (?,?,?,?,?)",
                                 (menu_id, cat, d.kind, d.name, pos))
        for dish_id in set(existing) - kept:
            removed_with_orders += db.meals_count(conn, "dish_id = ?", (dish_id,))
            conn.execute("DELETE FROM dishes WHERE id = ?", (dish_id,))
        saved = db.menu_with_dishes(conn, meal.isoformat())
    msg = f"Ementa de {timeutil.short_date(meal)} publicada."
    if removed_with_orders:
        msg += (f" Atenção: {removed_with_orders} reserva(s) eram de pratos removidos e mantêm o prato "
                "original — avise os colaboradores.")
    return {"ok": True, "menu": saved, "message": msg}


@app.delete("/api/admin/menus/{meal_date}")
def delete_menu(meal_date: str, _: bool = Depends(require_admin)):
    meal = _parse_date(meal_date)
    with db.session() as conn:
        count = db.meals_count(conn, "meal_date = ?", (meal.isoformat(),))
        if count:
            raise HTTPException(409, f"Não é possível apagar: existem {count} reserva(s) para este dia.")
        conn.execute("DELETE FROM menus WHERE meal_date = ?", (meal.isoformat(),))
    return {"ok": True, "message": "Ementa apagada."}


@app.get("/api/admin/day/{meal_date}")
def admin_day(meal_date: str, _: bool = Depends(require_admin)):
    meal = _parse_date(meal_date)
    with db.session() as conn:
        orders = db.day_orders(conn, meal.isoformat())
        menu = db.menu_with_dishes(conn, meal.isoformat())
        dinners = db.day_dinners(conn, meal.isoformat())
    return {
        "dinners": dinners, "dinner_label": config.DINNER_GUESTS_LABEL,
        "meal_date": meal.isoformat(),
        "long_date": timeutil.long_date(meal),
        "is_today": meal == timeutil.today(),
        "open": timeutil.orders_open(meal),
        "deadline": timeutil.deadline_for(meal).isoformat(timespec="minutes"),
        "menu": menu,
        "orders": orders,
        "confirmed_totals": db.totals(orders, only_confirmed=True),
        "reserved_totals": db.totals(orders, only_confirmed=False),
        "server_time": timeutil.iso_now(),
    }


def _report(meal: date) -> tuple[bytes, str]:
    with db.session() as conn:
        orders = db.day_orders(conn, meal.isoformat())
    return pdfs.confirmations_pdf(meal.isoformat(), orders), f"confirmados-{meal.isoformat()}.pdf"


@app.get("/api/admin/report/{meal_date}/pdf")
def report_pdf(meal_date: str, download: int = 0, _: bool = Depends(require_admin)):
    meal = _parse_date(meal_date)
    data, filename = _report(meal)
    disposition = "attachment" if download else "inline"
    return Response(data, media_type="application/pdf",
                    headers={"Content-Disposition": f'{disposition}; filename="{filename}"'})


@app.post("/api/admin/report/{meal_date}/email")
def report_email(meal_date: str, _: bool = Depends(require_admin)):
    meal = _parse_date(meal_date)
    data, filename = _report(meal)
    _store_pdf(f"relatorios/{meal.isoformat()}", filename, data)
    with db.session() as conn:
        totals = db.totals(db.day_orders(conn, meal.isoformat()), only_confirmed=True)
    try:
        sent_to = mailer.send(
            subject=f"[Refeitório] Almoços confirmados — {timeutil.short_date(meal)} ({totals['total']})",
            body=(f"Relatório de almoços confirmados de {timeutil.long_date(meal)}.\n\n"
                  + "".join(f"{CATEGORY_LABELS[c]}: {totals[c]}\n" for c in db.COUNT_CATEGORIES if c in CATEGORIES or totals[c])
                  + f"Total: {totals['total']}\n\nSegue o PDF em anexo.\n— Grupo Nova Imagem Refeitório"),
            attachments=[(filename, data)], kind="reports",
        )
    except mailer.MailError as exc:
        raise HTTPException(502, str(exc))
    return {"ok": True, "message": f"PDF enviado para {', '.join(sent_to)}."}


@app.post("/api/admin/orders/{order_id}/resend")
def resend_order(order_id: int, _: bool = Depends(require_admin)):
    with db.session() as conn:
        found = _full_order(conn, order_id)
        if not found:
            raise HTTPException(404, "Pedido não encontrado.")
        if found["category"] == db.NO_CHOICE:
            raise HTTPException(400, "Os almoços «Sem escolha» são confirmados no próprio dia e não enviam email.")
    process_order_email(order_id, "Reenvio de pedido")
    with db.session() as conn:
        order = _full_order(conn, order_id)
    if order["email_status"] == "enviado":
        return {"ok": True, "message": "Email reenviado para a cozinha."}
    raise HTTPException(502, order["email_error"] or "Não foi possível enviar o email.")


@app.post("/api/admin/test-email")
def test_email(_: bool = Depends(require_admin)):
    try:
        sent_to = mailer.send("[Refeitório] Teste de email",
                              "Este é um email de teste da aplicação Grupo Nova Imagem Refeitório.\n"
                              "A configuração SMTP está a funcionar.")
    except mailer.MailError as exc:
        raise HTTPException(502, str(exc))
    return {"ok": True, "message": f"Email de teste enviado para {', '.join(sent_to)}."}


@app.get("/api/admin/users")
def admin_users(_: bool = Depends(require_admin)):
    with db.session() as conn:
        rows = conn.execute(
            """SELECT u.id, u.name, u.email, u.company, u.created_at, u.avatar_emoji AS emoji,
                      (SELECT a.updated_at FROM user_avatars a WHERE a.user_id = u.id) AS avatar_at,
                      (SELECT COUNT(*) FROM orders o WHERE o.user_id = u.id) AS orders
                 FROM users u WHERE u.role = 'user' ORDER BY u.name COLLATE NOCASE""").fetchall()
    return {"users": [dict(r) for r in rows]}


@app.delete("/api/admin/users/{user_id}")
def delete_user(user_id: int, _: bool = Depends(require_admin)):
    with db.session() as conn:
        conn.execute("DELETE FROM users WHERE id = ? AND role = 'user'", (user_id,))
    return {"ok": True, "message": "Colaborador removido."}


# --------------------------------------------------------------------------- lista de pedidos (cozinha)

def _next_meal_with_menu() -> str:
    """Dia a mostrar por omissão: o próximo almoço cujo prazo já fechou, senão o próximo com ementa."""
    today = timeutil.today().isoformat()
    with db.session() as conn:
        rows = [r["meal_date"] for r in conn.execute(
            "SELECT meal_date FROM menus WHERE meal_date >= ? ORDER BY meal_date LIMIT 10", (today,)).fetchall()]
    future = [d for d in rows if d > today]
    closed = [d for d in future if not timeutil.orders_open(date.fromisoformat(d))]
    if closed:
        return closed[0]
    return future[0] if future else timeutil.next_meal_day().isoformat()


@app.get("/api/admin/orders-list")
def orders_list_default(_: bool = Depends(require_admin)):
    return orderlist.build(_next_meal_with_menu())


@app.get("/api/admin/orders-list/{meal_date}")
def orders_list(meal_date: str, _: bool = Depends(require_admin)):
    return orderlist.build(_parse_date(meal_date).isoformat())


@app.get("/api/admin/orders-list/{meal_date}/pdf")
def orders_list_pdf(meal_date: str, download: int = 0, _: bool = Depends(require_admin)):
    data, filename, _info = orderlist.pdf(_parse_date(meal_date).isoformat())
    return Response(data, media_type="application/pdf",
                    headers={"Content-Disposition": f'{"attachment" if download else "inline"}; filename="{filename}"'})


@app.post("/api/admin/orders-list/{meal_date}/email")
def orders_list_email(meal_date: str, _: bool = Depends(require_admin)):
    meal = _parse_date(meal_date).isoformat()
    try:
        status, sent = orderlist.send(meal)
    except mailer.MailError as exc:
        raise HTTPException(502, str(exc))
    if not sent:
        raise HTTPException(503, "O email não está configurado — a lista foi guardada no servidor.")
    return {"ok": True, "message": f"Lista de pedidos enviada para {', '.join(sent)}."}


def _total_boxes(t: dict) -> str:
    """Caixas de totais das páginas de impressão (uma por categoria + total)."""
    return ("".join(f"<div class='box {css}'><span>{label}</span><b>{t.get(key, 0)}</b>"
                    + (f"<small>{db.box_note(t, key)}</small>" if db.box_note(t, key) else "") + "</div>"
                    for key, label, css in db.boxes_for(t))
            + f"<div class='box total'><span>Total</span><b>{t.get('total', 0)}</b></div>")


def _cat_headers(cats=CATEGORIES) -> str:
    return "".join(f"<th>{db.COLUMN_LABELS[c]}</th>" for c in cats)


@app.get("/cozinha/lista-pedidos", response_class=HTMLResponse)
def orders_list_print(request: Request, data: str = ""):
    session = _session(request)
    if not session or session.get("r") not in ("admin", "sysadmin"):
        return RedirectResponse("/#/cozinha", status_code=303)
    d = orderlist.build(_parse_date(data).isoformat() if data else _next_meal_with_menu())
    e = html.escape
    t = d["totals"]
    dish_rows = "".join(
        f"<tr><td><span class='cat {x['category']}'>{dish_label(x['category'], x.get('kind', ''))}</span></td>"
        f"<td>{e(x['dish_name'])}</td><td class='qty'>{x['count']}</td></tr>" for x in d["dishes"]) \
        or "<tr><td colspan='3' class='empty'>Sem pedidos para este dia.</td></tr>"
    comp_cats = db.count_columns(d["companies"])
    comp_rows = "".join(
        f"<tr><td>{e(c['company'])}</td>" + "".join(f"<td>{c[k]}</td>" for k in comp_cats)
        + f"<td><b>{c['total']}</b></td></tr>" for c in d["companies"]) \
        or f"<tr><td colspan='{len(comp_cats) + 2}' class='empty'>—</td></tr>"
    groups = "".join(
        f"<div class='group {x['category']}'><h3>{dish_label(x['category'], x.get('kind', ''))} — {e(x['dish_name'])} "
        f"<span>({x['count']})</span></h3><ul>"
        + "".join(f"<li>☐ {e(p['name'])} <small>{e(p['company'])}</small></li>"
                  for p in sorted(x["people"], key=lambda p: (p["company"], p["name"])))
        + "</ul></div>" for x in d["dishes"])
    estado = "Pedidos fechados" if d["closed"] else "Pedidos ainda abertos"
    page = f"""<!doctype html><html lang="pt-PT"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Lista de pedidos — {e(d['long_date'])}</title><link rel="stylesheet" href="/static/css/print.css">
<style>.qty{{font-weight:800;font-size:13pt;text-align:center}} .group{{break-inside:avoid;margin-bottom:8px}}
.group h3{{color:#fff;padding:4px 8px;margin:10px 0 4px;font-size:11pt}} .group.carne h3{{background:#c0392b}}
.group.peixe h3{{background:#1f6fb2}} .group.vegan h3{{background:#2e8b57}} .group.dieta h3{{background:#8e44ad}}
.group ul{{columns:2;margin:0;padding-left:4px;list-style:none}}
.group li{{padding:2px 0;font-size:10.5pt}} .group small{{color:#6e727c}}</style></head><body>
<div class="toolbar no-print"><button onclick="window.print()">🖨️ Imprimir</button>
<a href="/api/admin/orders-list/{d['meal_date']}/pdf?download=1">⬇️ PDF</a><button onclick="window.close()">Fechar</button></div>
<main class="sheet">
<header class="brand"><div class="brand-id"><img src="/static/img/logo-gni-claro.png" alt="Grupo Nova Imagem"><span>REFEITÓRIO</span></div><small>Lista de pedidos para a cozinha</small></header>
<h1>Lista de pedidos</h1><p class="date">{e(d['long_date'].capitalize())} · {estado} (prazo: {e(d['deadline_text'])})</p>
<section class="totals">{_total_boxes(t)}</section>
<h2>1. Quantidades por prato</h2>
<table><thead><tr><th>Categoria</th><th>Prato</th><th>Qtd.</th></tr></thead><tbody>{dish_rows}</tbody></table>
<h2>2. Por empresa</h2>
<table><thead><tr><th>Empresa</th>{_cat_headers(comp_cats)}<th>Total</th></tr></thead><tbody>{comp_rows}</tbody></table>
<h2>3. Lista nominal por prato</h2>{groups or "<p class='pending'>Sem pedidos.</p>"}
<footer>Gerado em {timeutil.now().strftime('%d/%m/%Y %H:%M')} · Grupo Nova Imagem · Refeitório</footer></main>
<script>window.addEventListener('load', () => setTimeout(() => window.print(), 400));</script></body></html>"""
    return HTMLResponse(page)


# --------------------------------------------------------------------------- impressora da rede (cozinha)

class PrintIn(BaseModel):
    doc: str            # "lista" (lista de pedidos) ou "confirmados" (relatório final)
    date: str
    printer_id: int | None = None


@app.get("/api/admin/printers")
def kitchen_printers(_: bool = Depends(require_admin)):
    return {"printers": [{"id": p["id"], "name": p["name"], "is_default": p["is_default"], "pdf_ok": p["pdf_ok"]}
                         for p in printers.list_saved()]}


@app.post("/api/admin/print")
def print_on_network(body: PrintIn, _: bool = Depends(require_admin)):
    meal = _parse_date(body.date)
    if body.doc == "lista":
        data, _name, _info = orderlist.pdf(meal.isoformat())
        job = f"Lista de pedidos {timeutil.short_date(meal)}"
    elif body.doc == "confirmados":
        data, _name = _report(meal)
        job = f"Almocos confirmados {timeutil.short_date(meal)}"
    else:
        raise HTTPException(400, "Documento desconhecido.")
    try:
        p = printers.print_pdf(data, job, body.printer_id)
    except printers.PrintError as exc:
        raise HTTPException(502, str(exc))
    return {"ok": True, "message": f"Enviado para a impressora «{p['name']}»."}


# --------------------------------------------------------------------------- impressão A4

@app.get("/cozinha/imprimir", response_class=HTMLResponse)
def print_view(request: Request, data: str = ""):
    session = _session(request)
    if not session or session.get("r") not in ("admin", "sysadmin"):
        return RedirectResponse("/#/cozinha", status_code=303)
    meal = _parse_date(data) if data else timeutil.today()
    with db.session() as conn:
        orders = db.day_orders(conn, meal.isoformat())
    confirmed = [o for o in orders if o["confirmed_at"]]
    pending = [o for o in orders if not o["confirmed_at"]]
    totals = db.totals(orders, only_confirmed=True)
    e = html.escape

    rows = "".join(
        f"<tr><td>{i}</td><td>{e(o['user_name'])}</td><td>{e(o['company'] or '—')}</td>"
        f"<td><span class='cat {o['category']}'>{dish_label(o['category'], o.get('kind', ''))}</span></td>"
        f"<td>{e(o['dish_name'])}</td><td>{timeutil.fmt_time(o['confirmed_at'])}</td></tr>"
        for i, o in enumerate(confirmed, start=1)
    ) or "<tr><td colspan='6' class='empty'>Ainda não há almoços confirmados para este dia.</td></tr>"

    per_dish_html = ""
    for cat in db.COUNT_CATEGORIES:
        if cat == db.NO_CHOICE and not totals[cat]:
            continue
        counts: dict[str, int] = {}
        for o in confirmed:
            if o["category"] == cat:
                counts[o["dish_name"]] = counts.get(o["dish_name"], 0) + 1
        items = "".join(f"<li>{n} × {e(name)}</li>" for name, n in counts.items()) or "<li>—</li>"
        per_dish_html += f"<div class='dish {cat}'><h3>{CATEGORY_LABELS[cat]}: {totals[cat]}</h3><ul>{items}</ul></div>"

    pending_html = ""
    if pending:
        names = ", ".join(f"{e(o['user_name'])} ({dish_label(o['category'], o.get('kind', ''))})" for o in pending)
        pending_html = f"<p class='pending'><strong>Reservas sem confirmação ({len(pending)}):</strong> {names}</p>"

    page = f"""<!doctype html>
<html lang="pt-PT"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Almoços confirmados — {timeutil.short_date(meal)}</title>
<link rel="stylesheet" href="/static/css/print.css">
</head><body>
<div class="toolbar no-print">
  <button onclick="window.print()">🖨️ Imprimir</button>
  <a href="/api/admin/report/{meal.isoformat()}/pdf?download=1">⬇️ Descarregar PDF</a>
  <button onclick="window.close()">Fechar</button>
</div>
<main class="sheet">
  <header class="brand"><div class="brand-id"><img src="/static/img/logo-gni-claro.png" alt="Grupo Nova Imagem"><span>REFEITÓRIO</span></div>
  <small>Relatório de almoços confirmados</small></header>
  <h1>Almoços confirmados</h1>
  <p class="date">{e(timeutil.long_date(meal).capitalize())}</p>
  <section class="totals">{_total_boxes(totals)}</section>
  <table><thead><tr><th>N.º</th><th>Nome</th><th>Empresa</th><th>Categoria</th><th>Prato</th><th>Confirmou</th></tr></thead>
  <tbody>{rows}</tbody></table>
  <h2>Totais por categoria e prato</h2>
  <section class="dishes">{per_dish_html}</section>
  {pending_html}
  <footer>Gerado em {timeutil.now().strftime('%d/%m/%Y %H:%M')} · Grupo Nova Imagem · Refeitório</footer>
</main>
<script>window.addEventListener('load', () => setTimeout(() => window.print(), 400));</script>
</body></html>"""
    return HTMLResponse(page)


# --------------------------------------------------------------------------- demo (apenas fotografia automática)

if config.DEMO_MODE:
    @app.get("/_demo/entrar")
    def demo_login(perfil: str = "user", ir: str = ""):
        target = "/#" + ir if ir.startswith("/") and "//" not in ir else "/"
        response = RedirectResponse(target, status_code=303)
        if perfil == "login":
            response.delete_cookie(security.COOKIE_NAME, path="/")
        elif perfil == "admin":
            _set_session(response, "admin")
        elif perfil == "sysadmin":
            _set_session(response, "sysadmin")
        else:
            with db.session() as conn:
                row = conn.execute("SELECT id FROM users WHERE role = 'user' ORDER BY id LIMIT 1").fetchone()
            _set_session(response, "user", row["id"] if row else None)
        return response


# --------------------------------------------------------------------------- Administração

from .sysadmin import router as sysadmin_router  # noqa: E402

app.include_router(sysadmin_router)


# --------------------------------------------------------------------------- PWA / ficheiros estáticos

@app.get("/", include_in_schema=False)
def index():
    return FileResponse(config.STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/sw.js", include_in_schema=False)
def service_worker():
    return FileResponse(config.STATIC_DIR / "sw.js", media_type="application/javascript",
                        headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"})


@app.get("/manifest.json", include_in_schema=False)
def manifest():
    return FileResponse(config.STATIC_DIR / "manifest.json", media_type="application/manifest+json")


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return FileResponse(config.STATIC_DIR / "icons" / "favicon-48.png", media_type="image/png")


@app.get("/healthz", include_in_schema=False)
def health():
    return {"ok": True, "version": config.APP_VERSION, "time": timeutil.iso_now()}


app.mount("/static", StaticFiles(directory=config.STATIC_DIR), name="static")
