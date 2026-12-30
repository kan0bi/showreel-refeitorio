"""Teste de ponta a ponta (sem internet): python tests/smoke_test.py

Arranca a app com uma base de dados temporária e um servidor SMTP falso, e percorre o fluxo completo:
registo -> ementa -> pedido (PDF por email) -> prazo das 15h00 -> check-in -> relatório final,
dias sem almoços (fins de semana e feriados), contas da cozinha confirmadas por email, administradores a pedir
refeições, fotografia/emoji de perfil e impressão automática da lista quando os pedidos fecham.
"""
from __future__ import annotations

import email
import http.cookiejar
import json
import os
import socket
import socketserver
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

RECEIVED: list[email.message.Message] = []


class FakeSMTP(socketserver.StreamRequestHandler):
    def handle(self):
        self.wfile.write(b"220 fake ESMTP\r\n")
        data_mode, lines = False, []
        while True:
            line = self.rfile.readline()
            if not line:
                return
            if data_mode:
                if line in (b".\r\n", b".\n"):
                    RECEIVED.append(email.message_from_bytes(b"".join(lines)))
                    data_mode, lines = False, []
                    self.wfile.write(b"250 OK\r\n")
                else:
                    lines.append(line[1:] if line.startswith(b"..") else line)
                continue
            cmd = line.strip().upper()
            if cmd.startswith(b"EHLO") or cmd.startswith(b"HELO"):
                self.wfile.write(b"250-fake\r\n250 AUTH PLAIN LOGIN\r\n")
            elif cmd.startswith(b"AUTH"):
                self.wfile.write(b"235 OK\r\n")
            elif cmd == b"DATA":
                data_mode = True
                self.wfile.write(b"354 go\r\n")
            elif cmd == b"QUIT":
                self.wfile.write(b"221 bye\r\n")
                return
            else:
                self.wfile.write(b"250 OK\r\n")


PRINTED: list[tuple[str, bytes]] = []  # (protocolo, documento) recebidos pelas impressoras falsas


def start_fake_printers() -> tuple[int, int]:
    """Uma impressora IPP falsa (HTTP) e uma RAW/9100 falsa, em portas livres. Devolve (porta_ipp, porta_raw)."""
    import http.server
    import struct as _st
    from server import printers as P

    class IPPHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            op = _st.unpack(">H", body[2:4])[0]
            resp = _st.pack(">BBHI", 2, 0, 0, 1) + bytes([0x01])
            resp += P._attr(P.T_CHARSET, "attributes-charset", "utf-8") + P._attr(P.T_LANG, "attributes-natural-language", "pt-pt")
            if op == P.OP_GET_PRINTER_ATTRIBUTES:
                resp += bytes([0x04]) + P._attr(P.T_NAME, "printer-name", "Cozinha-Teste")
                resp += P._attr(P.T_TEXT, "printer-make-and-model", "Impressora Falsa 3000")
                resp += P._attr(P.T_MIME, "document-format-supported", "application/pdf") + P._attr(P.T_MIME, "", "image/urf")
            elif op == P.OP_PRINT_JOB:
                PRINTED.append(("ipp", body[body.index(b"%PDF"):], body[:body.index(b"%PDF")]))
                resp += bytes([0x02]) + P._attr(P.T_INTEGER, "job-id", _st.pack(">i", 7))
            resp += bytes([0x03])
            self.send_response(200)
            self.send_header("Content-Type", "application/ipp")
            self.send_header("Content-Length", str(len(resp)))
            self.end_headers()
            self.wfile.write(resp)

    class RawHandler(socketserver.StreamRequestHandler):
        def handle(self):
            PRINTED.append(("raw", self.rfile.read()))

    ipp = http.server.ThreadingHTTPServer(("127.0.0.1", 0), IPPHandler)
    raw = socketserver.ThreadingTCPServer(("127.0.0.1", 0), RawHandler)
    for srv in (ipp, raw):
        threading.Thread(target=srv.serve_forever, daemon=True).start()
    return ipp.server_address[1], raw.server_address[1]


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Client:
    def __init__(self, base: str):
        self.base = base
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def call(self, method: str, path: str, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method,
                                     headers={"Content-Type": "application/json"} if data else {})
        try:
            with self.opener.open(req, timeout=20) as r:
                raw = r.read()
                ctype = r.headers.get("Content-Type", "")
                return r.status, (json.loads(raw) if "json" in ctype else raw)
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                return e.code, json.loads(raw)
            except ValueError:
                return e.code, raw


def check(cond, msg):
    print(("  OK   " if cond else "  FALHA ") + msg)
    if not cond:
        raise SystemExit(1)


def main():
    smtp_port = free_port()
    smtp = socketserver.ThreadingTCPServer(("127.0.0.1", smtp_port), FakeSMTP)
    threading.Thread(target=smtp.serve_forever, daemon=True).start()

    work = tempfile.mkdtemp(prefix="refeitorio-test-")
    os.environ.update({
        "DATA_DIR": work, "ADMIN_USER": "cozinha", "ADMIN_PASS": "segredo", "SECRET_KEY": "teste",
        "AUTO_ORDERS_LIST": "false",  # o envio automático é testado à parte, de forma controlada
        "SYSADMIN_USER": "administrador", "SYSADMIN_PASS": "mestre",
        "SMTP_HOST": "127.0.0.1", "SMTP_PORT": str(smtp_port), "SMTP_USER": "u", "SMTP_PASS": "p",
        "SMTP_SECURE": "false", "SMTP_STARTTLS": "false", "KITCHEN_EMAIL": "cozinha@exemplo.pt",
    })
    import uvicorn

    from server import timeutil
    from server.app import app

    port = free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    base = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            urllib.request.urlopen(base + "/healthz", timeout=1)
            break
        except OSError:
            time.sleep(0.1)

    # O teste precisa que «hoje» seja um dia com almoços: ao fim de semana ou num feriado,
    # adianta o relógio da app para o próximo dia útil (mantendo a hora).
    if not timeutil.is_meal_day(timeutil.today()):
        _shift = timeutil.next_meal_day(timeutil.today()) - timeutil.today()
        _real_clock = timeutil.now
        timeutil.now = lambda: _real_clock() + _shift
    today = timeutil.today()
    tomorrow = timeutil.next_meal_day(today).isoformat()          # próximo dia com almoço
    later = timeutil.next_meal_day(today + timedelta(days=6)).isoformat()  # sempre com pedidos abertos
    menu = {"notes": "Sopa incluída 🍲", "dishes": {
        "carne": [{"name": "Bife grelhado", "kind": "vermelha"}, {"name": "Frango assado", "kind": "branca"}],
        "peixe": [{"name": "Bacalhau à Brás"}],
        "vegan": [{"name": "Caril de grão"}], "dieta": [{"name": "Pescada cozida 🥦"}]}}

    print("Cozinha")
    k = Client(base)
    check(k.call("POST", "/api/auth/admin-login", {"username": "cozinha", "password": "errada"})[0] == 401, "password errada é recusada")
    check(k.call("POST", "/api/auth/admin-login", {"username": "cozinha", "password": "segredo"})[0] == 200, "login da cozinha")
    bad = {"notes": "", "dishes": {"carne": [{"name": "X"}], "peixe": [], "vegan": [{"name": "Y"}], "dieta": [{"name": "Z"}]}}
    check(k.call("PUT", f"/api/admin/menus/{later}", bad)[0] == 400, "ementa sem Peixe é recusada (categorias obrigatórias)")
    no_diet = {"notes": "", "dishes": {**menu["dishes"], "dieta": []}}
    check(k.call("PUT", f"/api/admin/menus/{later}", no_diet)[0] == 400, "ementa sem prato de Dieta é recusada")
    three_meat = {"notes": "", "dishes": {**menu["dishes"], "carne": [{"name": "A"}, {"name": "B"}, {"name": "C"}]}}
    s, r = k.call("PUT", f"/api/admin/menus/{later}", three_meat)
    check(s == 400 and "no máximo 2" in r["detail"], "no máximo 2 pratos de carne")
    two_red = {"notes": "", "dishes": {**menu["dishes"], "carne": [{"name": "A", "kind": "vermelha"}, {"name": "B", "kind": "vermelha"}]}}
    s, r = k.call("PUT", f"/api/admin/menus/{later}", two_red)
    check(s == 400 and "carne vermelha" in r["detail"], "só 1 prato de carne vermelha (e 1 de carne branca)")
    two_fish = {"notes": "", "dishes": {**menu["dishes"], "peixe": [{"name": "A"}, {"name": "B"}]}}
    check(k.call("PUT", f"/api/admin/menus/{later}", two_fish)[0] == 400, "no máximo 1 prato de peixe")
    from datetime import date as _date
    saturday = today + timedelta(days=(5 - today.weekday()) % 7 or 7)
    s, r = k.call("PUT", f"/api/admin/menus/{saturday.isoformat()}", menu)
    check(s == 400 and "sábado" in r["detail"], "não há ementas ao sábado")
    check(k.call("PUT", f"/api/admin/menus/{(saturday + timedelta(days=1)).isoformat()}", menu)[0] == 400, "não há ementas ao domingo")
    xmas = _date(today.year if today < _date(today.year, 12, 25) else today.year + 1, 12, 25)
    while xmas.weekday() >= 5:  # o próximo Natal que calhe num dia útil (ao fim de semana a mensagem é outra)
        xmas = _date(xmas.year + 1, 12, 25)
    s, r = k.call("PUT", f"/api/admin/menus/{xmas.isoformat()}", menu)
    check(s == 400 and "feriado" in r["detail"] and "Natal" in r["detail"], "não há ementas nos feriados (Natal)")
    s, r = k.call("GET", f"/api/admin/menus/{xmas.isoformat()}")
    check(r["meal_day"] is False and r["next_meal_day"] > xmas.isoformat(), "editor indica o próximo dia com almoço")
    from server import db as _db
    if timeutil.is_meal_day(today):
        check(k.call("PUT", f"/api/admin/menus/{today.isoformat()}", menu)[0] == 200, f"ementa publicada para {today}")
    else:  # hoje é fim de semana/feriado: a ementa de hoje é criada diretamente, só para o teste
        with _db.session() as conn:
            mid = conn.execute("INSERT INTO menus (meal_date, created_at, updated_at) VALUES (?,?,?)",
                               (today.isoformat(), timeutil.iso_now(), timeutil.iso_now())).lastrowid
            for cat, items in menu["dishes"].items():
                for pos, d in enumerate(items):
                    conn.execute("INSERT INTO dishes (menu_id, category, name, position) VALUES (?,?,?,?)", (mid, cat, d["name"], pos))
    for d in (tomorrow, later):
        check(k.call("PUT", f"/api/admin/menus/{d}", menu)[0] == 200, f"ementa publicada para {d} (2 carne, peixe, vegan, dieta)")

    print("Colaborador")
    u = Client(base)
    check(u.call("GET", "/api/me/overview")[0] == 401, "sem sessão não vê ementas")
    check(u.call("POST", "/api/auth/register", {"name": "Ana Teste", "email": "ana@exemplo.pt", "password": "123456"})[0] == 400, "registo sem empresa é recusado")
    check(u.call("POST", "/api/auth/register", {"name": "Ana Teste", "email": "ana@exemplo.pt", "password": "123456", "company": "Outra"})[0] == 400, "empresa fora da lista é recusada")
    s, r = u.call("POST", "/api/auth/register", {"name": "Ana Teste", "email": "ana@exemplo.pt", "password": "123456", "company": "Light Film"})
    check(s == 200, "registo de colaborador")
    check(u.call("POST", "/api/auth/register", {"name": "Ana", "email": "ANA@exemplo.pt", "password": "123456", "company": "Showreel"})[0] == 409, "email duplicado é recusado")
    s, ov = u.call("GET", "/api/me/overview")
    check(s == 200 and len(ov["upcoming"]) == 2, "vê as ementas dos próximos dias")
    meat = ov["upcoming"][0]["menu"]["dishes"]["carne"]
    check([(m["kind"], m["label"]) for m in meat] == [("vermelha", "Carne vermelha"), ("branca", "Carne branca")]
          and len(ov["upcoming"][0]["menu"]["dishes"]["dieta"]) == 1,
          "a ementa tem separadores de carne vermelha e carne branca, e 1 prato de dieta")
    later_menu = next(x for x in ov["upcoming"] if x["meal_date"] == later)
    check(later_menu["open"], "ementa de depois de amanhã está aberta")
    dish = later_menu["menu"]["dishes"]["peixe"][0]["id"]
    s, r = u.call("PUT", f"/api/orders/{later}", {"dish_id": dish})
    check(s == 200 and r["order"]["category"] == "peixe", "pedido registado")
    for _ in range(50):
        if RECEIVED:
            break
        time.sleep(0.1)
    check(len(RECEIVED) == 1, "email enviado à cozinha automaticamente")
    att = [p for p in RECEIVED[0].walk() if p.get_content_type() == "application/pdf"]
    check(att and att[0].get_payload(decode=True).startswith(b"%PDF"), "email leva o PDF do pedido em anexo")
    check(RECEIVED[0]["To"] == "cozinha@exemplo.pt", "destinatário é o KITCHEN_EMAIL")

    tomorrow_menu = next(x for x in ov["upcoming"] if x["meal_date"] == tomorrow)
    s, r = u.call("PUT", f"/api/orders/{tomorrow}", {"dish_id": tomorrow_menu["menu"]["dishes"]["carne"][0]["id"]})
    tomorrow_accepted = timeutil.orders_open(timeutil.parse_date(tomorrow))
    if tomorrow_accepted:
        check(s == 200, "antes das 15h00 o pedido para o próximo dia é aceite")
    else:
        check(s == 403 and "15h00" in r["detail"], "depois das 15h00 o pedido para o próximo dia é bloqueado com mensagem")
    s, r = u.call("PUT", f"/api/orders/{later}", {"dish_id": later_menu["menu"]["dishes"]["dieta"][0]["id"]})
    check(s == 200 and r["order"]["category"] == "dieta", "pedido de prato de dieta")
    u.call("PUT", f"/api/orders/{later}", {"dish_id": dish})  # volta ao peixe

    print("Perfil: fotografia e emoji")
    import base64 as _b64
    png = _b64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8DwHwAFBQIAX8jx0gAAAABJRU5ErkJggg==")
    s, r = u.call("PUT", "/api/me/avatar", {"image": "data:image/png;base64," + _b64.b64encode(png).decode()})
    check(s == 200 and r["avatar_at"], "colaborador guarda uma fotografia de perfil")
    check(u.call("PUT", "/api/me/avatar", {"image": "data:image/png;base64," + _b64.b64encode(b"<script>").decode()})[0] == 400,
          "ficheiro que não é imagem é recusado")
    me = u.call("GET", "/api/session")[1]["user"]
    s, img = u.call("GET", f"/avatar/{me['id']}")
    check(s == 200 and img == png, "a fotografia é servida a quem tem sessão")
    check(Client(base).call("GET", f"/avatar/{me['id']}")[0] == 401, "sem sessão não se vê a fotografia")
    check(u.call("PUT", "/api/me/emoji", {"emoji": "👩‍🍳"})[0] == 200 and u.call("GET", "/api/session")[1]["user"]["emoji"] == "👩‍🍳",
          "colaborador escolhe um emoji")
    check(u.call("PUT", "/api/me/emoji", {"emoji": "<b>x"})[0] == 400, "texto que não é emoji é recusado")

    # Reserva para hoje (inserida diretamente, porque o prazo de hoje já passou)
    from server import db
    with db.session() as conn:
        conn.execute("UPDATE users SET name = 'Ana Teste 🎬' WHERE email = 'ana@exemplo.pt'")  # emojis no nome não estragam os PDFs
    with db.session() as conn:
        dish_today = db.menu_with_dishes(conn, today.isoformat())["dishes"]["vegan"][0]
        uid = conn.execute("SELECT id FROM users WHERE email='ana@exemplo.pt'").fetchone()[0]
        now = timeutil.iso_now()
        conn.execute("INSERT INTO orders (user_id, meal_date, dish_id, category, dish_name, created_at, updated_at) "
                     "VALUES (?,?,?,?,?,?,?)", (uid, today.isoformat(), dish_today["id"], "vegan", dish_today["name"], now, now))
    s, r = u.call("POST", "/api/checkin")
    check(s == 200 and r["order"]["confirmed_at"], "check-in no dia do almoço")
    s, pdf = u.call("GET", f"/api/me/orders/{later}/pdf")
    check(s == 200 and pdf.startswith(b"%PDF"), "colaborador descarrega o seu comprovativo")

    print("Relatório da cozinha")
    s, d = k.call("GET", f"/api/admin/day/{today.isoformat()}")
    check(s == 200 and d["confirmed_totals"]["vegan"] == 1 and d["confirmed_totals"]["total"] == 1, "tempo real: 1 confirmado (Vegan)")
    s, pdf = k.call("GET", f"/api/admin/report/{today.isoformat()}/pdf")
    check(s == 200 and pdf.startswith(b"%PDF"), "PDF final de confirmações")
    s, html = k.call("GET", f"/cozinha/imprimir?data={today.isoformat()}")
    check(s == 200 and b"window.print" in html and b"Ana Teste" in html and b"Dieta" in html, "página de impressão A4 (com Dieta)")
    check(d["orders"][0]["emoji"] == "👩‍🍳" and d["orders"][0]["avatar_at"], "lista da cozinha mostra fotografia/emoji")
    before = len(RECEIVED)
    s, r = k.call("POST", f"/api/admin/report/{today.isoformat()}/email")
    check(s == 200 and len(RECEIVED) == before + 1, "PDF final enviado por email")
    check(u.call("GET", "/api/admin/day/" + today.isoformat())[0] == 401, "colaborador não acede ao painel da cozinha")
    check(k.call("DELETE", f"/api/admin/menus/{later}")[0] == 409, "não apaga ementa com reservas")

    import re as _re0

    def _last_token(address):
        msg = next(m for m in reversed(RECEIVED) if m["To"] == address)
        return _re0.search(r"/confirmar-email\?token=([\w-]+)", msg.get_payload(decode=True).decode("utf-8")).group(1)

    print("Administração")
    a = Client(base)
    check(a.call("POST", "/api/auth/sysadmin-login", {"username": "administrador", "password": "x"})[0] == 401, "password errada é recusada")
    check(a.call("POST", "/api/auth/sysadmin-login", {"username": "administrador", "password": "mestre"})[0] == 200, "login de administrador")
    check(k.call("GET", "/api/sys/users")[0] == 401, "cozinha não acede à Administração")
    check(a.call("GET", f"/api/admin/day/{today.isoformat()}")[0] == 200, "administrador também abre o painel da cozinha")
    before = len(RECEIVED)
    s, r = a.call("POST", "/api/sys/users", {"name": "Rui Chefe", "email": "rui@exemplo.pt", "password": "cozinha1", "role": "kitchen"})
    check(s == 200 and len(RECEIVED) == before + 1 and RECEIVED[-1]["To"] == "rui@exemplo.pt"
          and "cozinha" in RECEIVED[-1]["Subject"], "cria conta de cozinha e envia email de confirmação")
    s, r = a.call("POST", "/api/sys/users", {"name": "Bruno Novo", "email": "bruno@exemplo.pt", "password": "123456", "role": "user", "company": "Nova Imagem"})
    check(s == 200, "cria conta de colaborador")
    k2 = Client(base)
    s, r = k2.call("POST", "/api/auth/admin-login", {"username": "rui@exemplo.pt", "password": "cozinha1"})
    check(s == 403 and r.get("unverified"), "conta de cozinha não entra antes de confirmar o email")
    old_tok = _last_token("rui@exemplo.pt")
    check(k2.call("POST", "/api/auth/resend-confirmation", {"email": "rui@exemplo.pt"})[0] == 200 and _last_token("rui@exemplo.pt") != old_tok,
          "conta de cozinha pede novo email de confirmação")
    s, page = k2.call("GET", f"/confirmar-email?token={_last_token('rui@exemplo.pt')}")
    check(s == 200 and b"#/cozinha" in page, "link do email confirma a conta da cozinha")
    check(k2.call("POST", "/api/auth/admin-login", {"username": "rui@exemplo.pt", "password": "cozinha1"})[0] == 200, "conta de cozinha confirmada entra no painel da cozinha")
    check(k2.call("GET", f"/api/admin/day/{today.isoformat()}")[0] == 200, "conta de cozinha vê os confirmados")
    check(Client(base).call("POST", "/api/auth/login", {"email": "rui@exemplo.pt", "password": "cozinha1"})[0] == 403, "conta de cozinha não entra como colaborador")
    users = a.call("GET", "/api/sys/users")[1]["users"]
    bruno = next(x for x in users if x["email"] == "bruno@exemplo.pt")
    check(a.call("PUT", f"/api/sys/users/{bruno['id']}", {"name": "Bruno Novo", "email": "bruno@exemplo.pt", "role": "user", "active": False, "company": "Nova Imagem"})[0] == 200, "desativa conta")
    check(Client(base).call("POST", "/api/auth/login", {"email": "bruno@exemplo.pt", "password": "123456"})[0] == 403, "conta desativada não entra")
    rui = next(x for x in users if x["email"] == "rui@exemplo.pt")
    a.call("PUT", f"/api/sys/users/{rui['id']}", {"name": "Rui Chefe", "email": "rui@exemplo.pt", "role": "kitchen", "active": False})
    check(k2.call("GET", f"/api/admin/day/{today.isoformat()}")[0] == 401, "sessão de cozinha desativada deixa de funcionar")

    check(a.call("POST", "/api/sys/email/recipients", {"email": "chefe@exemplo.pt", "name": "Chefe"})[0] == 200, "adiciona conta de email de destino")
    check(a.call("POST", "/api/sys/email/recipients", {"email": "gestao@exemplo.pt", "receive_orders": False})[0] == 200, "adiciona conta só para relatórios")
    check(a.call("PUT", "/api/sys/email/smtp", {"host": "127.0.0.1", "port": smtp_port, "user": "outra", "password": "p2",
                                                "secure": False, "starttls": False, "sender": "refeitorio@exemplo.pt"})[0] == 200, "guarda conta de envio na app")
    s, em = a.call("GET", "/api/sys/email")
    check(em["smtp"]["source"] == "app" and em["effective_orders"] == ["chefe@exemplo.pt"], "pedidos vão só para as contas marcadas")
    before = len(RECEIVED)
    check(a.call("POST", "/api/sys/email/test", {"to": ""})[0] == 200 and len(RECEIVED) == before + 1, "email de teste enviado")
    check(RECEIVED[-1]["To"] == "chefe@exemplo.pt", "teste vai para as contas de destino")
    s, r = k.call("POST", f"/api/admin/report/{today.isoformat()}/email")
    check(s == 200 and "gestao@exemplo.pt" in RECEIVED[-1]["To"] and "chefe@exemplo.pt" in RECEIVED[-1]["To"], "relatório vai para as contas de relatórios")

    q = f"de={today.isoformat()}&ate={later}"
    s, lst = a.call("GET", f"/api/sys/meals?{q}")
    expected = 2 + (1 if tomorrow_accepted else 0)
    check(s == 200 and lst["totals"]["total"] == expected and len(lst["per_day"]) == expected, "lista de refeições do período")
    s, lst2 = a.call("GET", f"/api/sys/meals?{q}&categoria=peixe")
    check(lst2["totals"]["total"] == 1, "filtro por categoria")
    s, pdf2 = a.call("GET", f"/api/sys/meals/pdf?{q}")
    check(s == 200 and pdf2.startswith(b"%PDF"), "lista em PDF")
    s, csvb = a.call("GET", f"/api/sys/meals/csv?{q}")
    check(s == 200 and "Ana Teste".encode() in csvb, "lista em Excel (CSV)")
    s, page = a.call("GET", f"/admin/imprimir-lista?{q}")
    check(s == 200 and b"window.print" in page, "lista pronta a imprimir (A4)")
    before = len(RECEIVED)
    check(a.call("POST", f"/api/sys/meals/email?{q}")[0] == 200 and len(RECEIVED) == before + 1, "lista enviada por email")
    s, page = a.call("GET", "/admin/teste-impressora?tipo=a4")
    check(s == 200 and b"window.print" in page, "página de teste de impressora A4")
    s, page = a.call("GET", "/admin/teste-impressora?tipo=talao")
    check(s == 200 and b"80mm" in page, "teste de talão 80 mm")
    s, tp = a.call("GET", "/api/sys/printer-test.pdf")
    check(s == 200 and tp.startswith(b"%PDF"), "PDF de teste de impressora")
    print("Prazo 15h00 em dias úteis (sem feriados), empresa e lista de pedidos da cozinha")
    from datetime import date as _d
    from server import config as _cfg, orderlist
    dl = timeutil.deadline_for(_d(2026, 12, 7))  # segunda-feira
    check(dl.strftime("%Y-%m-%d %H:%M") == "2026-12-04 15:00", "almoço de segunda fecha na sexta às 15h00")
    dl = timeutil.deadline_for(_d(2026, 12, 10))  # quinta-feira
    check(dl.strftime("%Y-%m-%d %H:%M") == "2026-12-09 15:00", "almoço de quinta fecha na quarta às 15h00")
    dl = timeutil.deadline_for(_d(2026, 12, 9))  # quarta-feira; terça 8/12 é feriado
    check(dl.strftime("%Y-%m-%d %H:%M") == "2026-12-07 15:00", "almoço depois de feriado fecha no dia útil antes do feriado")
    check(timeutil.holiday_name(_d(2026, 4, 3)) == "Sexta-feira Santa" and timeutil.holiday_name(_d(2026, 6, 4)) == "Corpo de Deus",
          "feriados móveis calculados (Sexta-feira Santa, Corpo de Deus)")
    check(not timeutil.orders_open(_d(2030, 12, 25)), "nunca se pode pedir para um feriado")
    check(Client(base).call("GET", "/api/session")[1]["deadline_label"] == "15h00", "a app mostra o prazo das 15h00")
    from server.version import __version__
    check(Client(base).call("GET", "/api/session")[1]["version"] == __version__
          and Client(base).call("GET", "/healthz")[1]["version"] == __version__, f"a app indica a versão instalada (v{__version__})")
    first_order_mail = next(m for m in RECEIVED if any((p.get_filename() or "").startswith("pedido-") for p in m.walk()))
    check("Empresa: Light Film" in first_order_mail.get_payload()[0].get_payload(decode=True).decode("utf-8"), "email do pedido indica a empresa")
    s, ol = k.call("GET", f"/api/admin/orders-list/{today.isoformat()}")
    check(s == 200 and ol["totals"]["total"] == 1 and ol["closed"], "lista de pedidos do dia (fechada)")
    check(ol["companies"][0]["company"] == "Light Film" and ol["dishes"][0]["people"][0]["company"] == "Light Film", "lista organizada por prato e por empresa")
    s, olpdf = k.call("GET", f"/api/admin/orders-list/{today.isoformat()}/pdf")
    check(s == 200 and olpdf.startswith(b"%PDF"), "lista de pedidos em PDF")
    s, page = k.call("GET", f"/cozinha/lista-pedidos?data={today.isoformat()}")
    check(s == 200 and b"Light Film" in page and b"window.print" in page, "lista de pedidos pronta a imprimir (A4)")
    check(Client(base).call("GET", f"/api/admin/orders-list/{today.isoformat()}")[0] == 401, "lista de pedidos só para a cozinha")
    before = len(RECEIVED)
    _cfg.AUTO_ORDERS_LIST = True
    done = orderlist.close_due_lists()
    check(today.isoformat() in done and later not in done, "no fim do prazo a lista fecha sozinha (só dias já fechados)")
    sent_lists = [m for m in RECEIVED[before:] if any((p.get_filename() or "").startswith("lista-pedidos-") for p in m.walk())]
    check(len(sent_lists) == 1 and "gestao@exemplo.pt" in sent_lists[0]["To"], "lista enviada automaticamente por email à cozinha")
    check(orderlist.auto_print(today.isoformat()) == " · sem impressora configurada",
          "sem impressora configurada, a impressão automática avisa")
    check(orderlist.close_due_lists() == [], "a lista automática é enviada uma só vez")
    check(k.call("GET", f"/api/admin/orders-list/{today.isoformat()}")[1]["list_sent_at"] != "", "painel mostra quando a lista foi enviada")
    with open(Path(work) / "lista-pedidos.pdf", "wb") as f:
        f.write(olpdf)

    print("Impressoras da rede")
    from server import printers as _pr
    ipp_port, raw_port = start_fake_printers()
    found = _pr.scan("127.0.0.1/32", ipp_port=ipp_port, raw_port=raw_port)
    check(len(found["printers"]) == 1 and found["printers"][0]["model"] == "Impressora Falsa 3000" and found["printers"][0]["pdf_ok"] is True,
          "procura na rede encontra a impressora e lê o modelo (IPP)")
    check(k.call("GET", "/api/sys/printers")[0] == 401, "só a Administração gere impressoras")
    s, r = a.call("POST", "/api/sys/printers", {"host": "127.0.0.1", "port": ipp_port, "protocol": "ipp"})
    check(s == 200 and r["printer"]["name"] == "Cozinha-Teste" and r["printer"]["is_default"] == 1, "adiciona impressora IPP (fica predefinida)")
    s, r = a.call("POST", "/api/sys/printers", {"name": "Talões", "host": "127.0.0.1", "port": raw_port, "protocol": "raw"})
    check(s == 200, "adiciona impressora RAW / 9100")
    raw_id = r["printer"]["id"]
    check(a.call("POST", "/api/sys/printers", {"host": "127.0.0.1", "port": free_port(), "protocol": "raw"})[0] == 400, "endereço sem impressora é recusado")
    PRINTED.clear()
    s, r = a.call("POST", f"/api/sys/printers/{raw_id}/test")
    time.sleep(0.3)
    check(s == 200 and PRINTED and PRINTED[-1][0] == "raw" and PRINTED[-1][1].startswith(b"%PDF"), "página de teste impressa pela porta 9100")
    s, r = k.call("POST", "/api/admin/print", {"doc": "lista", "date": today.isoformat()})
    time.sleep(0.3)
    check(s == 200 and PRINTED[-1][0] == "ipp" and PRINTED[-1][1].startswith(b"%PDF"), "cozinha imprime a lista de pedidos na impressora predefinida (IPP)")
    s, r = k.call("POST", "/api/admin/print", {"doc": "confirmados", "date": today.isoformat(), "printer_id": raw_id})
    time.sleep(0.3)
    check(s == 200 and PRINTED[-1][0] == "raw", "cozinha escolhe outra impressora")
    check(a.call("GET", "/api/sys/printers")[1]["auto_print_list"] is True, "impressão automática da lista ligada por omissão")
    # simula o relógio no dia útil antes de «later»: às 15h00 a lista desse dia fecha e segue por email (sem imprimir);
    # às 15h30 sai na impressora — só essa. Listas atrasadas de outros dias seguem por email mas NÃO são impressas.
    with db.session() as conn:
        conn.execute("UPDATE menus SET list_sent_at = '', list_status = '', list_printed_at = '' WHERE meal_date IN (?, ?)",
                     (tomorrow, later))
    # dia em que os pedidos de «later» fecham; a ementa desse dia tem a lista por tratar (prazo foi no dia anterior)
    close_day = timeutil.deadline_for(_d.fromisoformat(later)).date()
    if close_day > today:
        k.call("PUT", f"/api/admin/menus/{close_day.isoformat()}", menu)
    real_now = timeutil.now
    deadline = timeutil.deadline_for(_d.fromisoformat(later))
    check(deadline.strftime("%H:%M") == "15:00" and orderlist.print_time_for(_d.fromisoformat(later)).strftime("%H:%M") == "15:30",
          "os pedidos fecham às 15h00 e a impressão automática é às 15h30")
    try:
        # 15:00:30 — fecha e envia por email; ainda não imprime
        timeutil.now = lambda: deadline + timedelta(seconds=30)
        n_before, mails_before = len(PRINTED), len(RECEIVED)
        done = orderlist.close_due_lists()
        printed = orderlist.print_due_lists()
        time.sleep(0.3)
        check(later in done and len(RECEIVED) > mails_before and not printed and len(PRINTED) == n_before,
              "às 15h00 a lista fecha e segue por email, mas ainda não sai na impressora")
        st_late = k.call("GET", f"/api/admin/orders-list/{close_day.isoformat()}")[1]["list_status"]
        check(close_day.isoformat() in done and "não impressa" in st_late,
              "listas atrasadas de outros dias (ex.: servidor desligado) seguem por email mas não saem na impressora")
        # 15:30:30 — sai na impressora, só a lista do dia que fechou
        timeutil.now = lambda: deadline + timedelta(minutes=30, seconds=30)
        check(orderlist.print_due(_d.fromisoformat(later)) and not orderlist.print_due(close_day),
              "às 15h30 só o dia cujos pedidos fecharam hoje é para imprimir")
        printed = orderlist.print_due_lists()
        time.sleep(0.3)
        check(printed == [later] and len(PRINTED) == n_before + 1 and PRINTED[-1][0] == "ipp",
              "às 15h30 a lista do dia sai na impressora predefinida (e só essa)")
        check(orderlist.print_due_lists() == [] and len(PRINTED) == n_before + 1, "nunca imprime a mesma lista duas vezes")
        st_later = k.call("GET", f"/api/admin/orders-list/{later}")[1]["list_status"]
        check("enviada" in st_later and "impressa" in st_later, "o estado da lista indica o email e a impressão")
    finally:
        timeutil.now = real_now
    check(a.call("PUT", "/api/sys/printers/settings", {"auto_print_list": False})[0] == 200
          and orderlist.auto_print(today.isoformat()) == "", "a Administração pode desligar a impressão automática")
    a.call("PUT", "/api/sys/printers/settings", {"auto_print_list": True})
    check(a.call("GET", "/api/sys/printers")[1]["auto_print_color"] == "cor", "impressão automática a cores por omissão")
    s, r = a.call("PUT", "/api/sys/printers/settings", {"auto_print_color": "pb"})
    check(s == 200 and a.call("GET", "/api/sys/printers")[1]["auto_print_color"] == "pb" and not orderlist.auto_print_color(),
          "a Administração escolhe imprimir a preto e branco")
    check(a.call("PUT", "/api/sys/printers/settings", {"auto_print_color": "azul"})[0] == 400, "opção de cor inválida é recusada")
    mono_pdf = orderlist.pdf(today.isoformat(), mono=True)[0]
    check(mono_pdf.startswith(b"%PDF") and mono_pdf != orderlist.pdf(today.isoformat())[0], "lista em PDF a preto e branco")
    PRINTED.clear()
    st = orderlist.auto_print(today.isoformat())
    time.sleep(0.3)
    check("a preto e branco" in st and PRINTED and b"monochrome" in PRINTED[-1][2],
          "impressão automática a preto e branco (pede «monochrome» à impressora IPP)")
    a.call("PUT", "/api/sys/printers/settings", {"auto_print_color": "cor"})

    print("Convites: almoço para convidados (permissão dada pela Administração, conta a conta)")
    ana_id = u.call("GET", "/api/session")[1]["user"]["id"]
    lm = u.call("GET", "/api/me/overview")[1]
    lmenu = next(x for x in lm["upcoming"] if x["meal_date"] == later)["menu"]
    fish_id, red_id = lmenu["dishes"]["peixe"][0]["id"], lmenu["dishes"]["carne"][0]["id"]
    check(u.call("GET", "/api/session")[1]["user"]["can_invite"] == 0, "por omissão as contas não têm convites")
    s, r = u.call("POST", "/api/guests", {"meal_date": later, "guest_name": "Carlos Visita", "dish_id": fish_id})
    check(s == 403 and "Administração" in r["detail"], "sem permissão, não se pode convidar")
    ana = next(x for x in a.call("GET", "/api/sys/users")[1]["users"] if x["id"] == ana_id)
    s, r = a.call("PUT", f"/api/sys/users/{ana_id}", {"name": ana["name"], "email": ana["email"], "role": "user",
                                                    "active": True, "company": ana["company"], "can_invite": True})
    check(s == 200 and u.call("GET", "/api/session")[1]["user"]["can_invite"] == 1, "a Administração ativa os convites nesta conta")
    s, r = u.call("POST", "/api/guests", {"meal_date": later, "guest_name": "Carlos Visita", "dish_id": fish_id})
    check(s == 200 and len(r["guests"]) == 1 and r["guests"][0]["company"] == ana["company"],
          "o utilizador convida uma pessoa (sem escolher, fica na empresa de quem convida)")
    other = next(c for c in ("Nova Imagem", "Light Film", "Showreel") if c != ana["company"])
    s, r = u.call("POST", "/api/guests", {"meal_date": later, "guest_name": "Vera Parceira", "company": other, "dish_id": fish_id})
    gid_vera = r["guests"][-1]["id"]
    check(s == 200 and r["guests"][-1]["company"] == other, f"no convite escolhe-se a empresa ({other})")
    check(u.call("POST", "/api/guests", {"meal_date": later, "guest_name": "X Y", "company": "Outra", "dish_id": fish_id})[0] == 400,
          "empresa fora da lista é recusada")
    s, dlv = k.call("GET", f"/api/admin/day/{later}")
    vera = next(o for o in dlv["orders"] if o["is_guest"] and o["guest_name"] == "Vera Parceira")
    check(vera["company"] == other and vera["user_id"] == ana_id and "(convidado de " in vera["user_name"],
          "a cozinha vê o convidado na empresa escolhida, e continua associado à conta de quem convidou")
    s, ml = a.call("GET", f"/api/sys/meals?de={later}&ate={later}&empresa={other.replace(' ', '%20')}")
    check(any(r["user_name"].startswith("Vera Parceira") for r in ml["rows"]), "nas Listas de refeições, o filtro por empresa inclui o convidado")
    s, r = u.call("PUT", f"/api/guests/{gid_vera}", {"company": ana["company"]})
    check(s == 200 and next(g for g in r["guests"] if g["id"] == gid_vera)["company"] == ana["company"], "muda a empresa do convidado")
    u.call("DELETE", f"/api/guests/{gid_vera}")
    s, r = u.call("POST", "/api/guests", {"meal_date": later, "guest_name": "Rita Cliente", "dish_id": red_id})
    gid_rita = r["guests"][-1]["id"]
    check(s == 200 and r["guests"][-1]["label"] == "Carne vermelha", "segundo convidado (carne vermelha)")
    check(u.call("POST", "/api/guests", {"meal_date": later, "guest_name": " ", "dish_id": fish_id})[0] == 400, "convidado sem nome é recusado")
    check(u.call("POST", "/api/guests", {"meal_date": later, "guest_name": "X Y", "dish_id": 999999})[0] == 400, "prato inválido é recusado")
    check(u.call("PUT", f"/api/guests/{gid_rita}", {"dish_id": fish_id})[1]["guests"][-1]["category"] == "peixe", "muda o prato do convidado")
    check(Client(base).call("POST", "/api/guests", {"meal_date": later, "guest_name": "A B", "dish_id": fish_id})[0] == 401, "sem sessão não se convida")
    s, dl = k.call("GET", f"/api/admin/day/{later}")
    guests_rows = [o for o in dl["orders"] if o["is_guest"]]
    check(len(guests_rows) == 2 and all("(convidado de " in o["user_name"] for o in guests_rows)
          and all(o["company"] == ana["company"] for o in guests_rows), "a cozinha vê os convidados (com quem os convidou e a empresa)")
    s, lst = k.call("GET", f"/api/admin/orders-list/{later}")
    check(lst["totals"]["total"] == dl["reserved_totals"]["total"] and lst["totals"]["peixe"] >= 2, "os convidados contam nos totais da lista de pedidos")
    s, html = k.call("GET", f"/cozinha/lista-pedidos?data={later}")
    check(b"Carlos Visita" in html, "os convidados aparecem na lista impressa")
    s, ml = a.call("GET", f"/api/sys/meals?de={later}&ate={later}&utilizador={ana_id}")
    check(s == 200 and sum(1 for r in ml["rows"] if r["is_guest"]) == 2, "nas Listas de refeições, os convidados ficam registados na conta de quem convidou")
    s, ov = u.call("GET", "/api/me/overview")
    check(len(next(x for x in ov["upcoming"] if x["meal_date"] == later)["my_guests"]) == 2, "o utilizador vê os seus convidados na ementa")
    s, gv = u.call("GET", "/api/me/guests")
    check(s == 200 and gv["total"] == 2, "separador «Convites» com os convites da conta")
    # convidados de hoje (inseridos diretamente, o prazo de hoje já passou): confirmados no check-in de quem convidou
    with db.session() as conn:
        dtoday = db.menu_with_dishes(conn, today.isoformat())["dishes"]["vegan"][0]
        conn.execute("INSERT INTO guest_orders (host_user_id, meal_date, guest_name, dish_id, category, dish_name, created_at, updated_at) "
                     "VALUES (?,?,?,?,?,?,?,?)", (ana_id, today.isoformat(), "Paula Hoje", dtoday["id"], "vegan", dtoday["name"],
                                                  timeutil.iso_now(), timeutil.iso_now()))
    s, r = u.call("POST", "/api/checkin")
    check(s == 200 and r["guests"] == 1, "no check-in, os convidados de hoje ficam confirmados com quem convidou")
    s, d = k.call("GET", f"/api/admin/day/{today.isoformat()}")
    check(any(o["is_guest"] and o["confirmed_at"] for o in d["orders"]), "a cozinha vê o convidado confirmado")
    check(u.call("DELETE", f"/api/guests/{gid_rita}")[0] == 200 and len(u.call("GET", "/api/me/guests")[1]["upcoming"][-1]["guests"]) >= 0,
          "o utilizador anula um convite")
    s, r = a.call("PUT", f"/api/sys/users/{ana_id}", {"name": ana["name"], "email": ana["email"], "role": "user",
                                                    "active": True, "company": ana["company"], "can_invite": False})
    check(u.call("POST", "/api/guests", {"meal_date": later, "guest_name": "Novo", "dish_id": fish_id})[0] == 403
          and k.call("GET", f"/api/admin/day/{later}")[1]["reserved_totals"]["total"] == dl["reserved_totals"]["total"] - 1,
          "desativar os convites impede novos convites, mas os já feitos mantêm-se para a cozinha")
    check(k.call("DELETE", f"/api/admin/menus/{later}")[0] == 409, "não se apaga uma ementa com convidados/reservas")

    print("Feriados acrescentados pela Administração")
    extra = timeutil.next_meal_day(_d.fromisoformat(later))
    check(k.call("PUT", f"/api/admin/menus/{extra.isoformat()}", menu)[0] == 200, "dia útil normal aceita ementa")
    check(a.call("POST", "/api/sys/holidays", {"date": extra.isoformat(), "name": "Feriado municipal"})[0] == 200, "acrescenta feriado municipal")
    s, r = k.call("PUT", f"/api/admin/menus/{extra.isoformat()}", menu)
    if not (s == 400 and "Feriado municipal" in r.get("detail", "")):
        print("     resposta inesperada:", s, r)
    check(s == 400 and "Feriado municipal" in r["detail"], "no feriado acrescentado já não há ementas")
    hol = a.call("GET", f"/api/sys/holidays?ano={extra.year}")[1]
    check(any(x["date"] == extra.isoformat() and not x["national"] for x in hol["days"]), "lista de feriados mostra o acrescentado")
    check(a.call("DELETE", f"/api/sys/holidays/{extra.isoformat()}")[0] == 200 and timeutil.is_meal_day(extra), "remove o feriado")
    check(k.call("GET", "/api/sys/holidays")[0] == 401, "só a Administração gere feriados")

    print("Credenciais de Administração confirmadas por email")
    import re as _re

    def last_link(address):
        msg = next(m for m in reversed(RECEIVED) if m["To"] == address)
        body = msg.get_payload(decode=True).decode("utf-8")
        return _re.search(r"/confirmar-email\?token=([\w-]+)", body).group(1)

    from server import verify
    setup = Client(base).call("GET", "/api/auth/sysadmin-setup")[1]
    check(setup["initial_active"] is True and setup["can_create"] is False, "credenciais iniciais ativas; criação pública desligada")
    check(Client(base).call("POST", "/api/auth/sysadmin-register", {"name": "Intruso", "email": "x@exemplo.pt", "password": "segura123"})[0] == 403, "ninguém cria administradores sem iniciar sessão")
    check(a.call("GET", "/api/session")[1].get("initial") is True, "a sessão indica que se está a usar as credenciais iniciais")
    check(a.call("POST", "/api/sys/users", {"name": "Marta Admin", "email": "marta@exemplo.pt", "password": "curta", "role": "sysadmin"})[0] == 400, "palavra-passe curta é recusada")
    before = len(RECEIVED)
    s, r = a.call("POST", "/api/sys/users", {"name": "Marta Admin", "email": "marta@exemplo.pt", "password": "segura123", "role": "sysadmin"})
    check(s == 200 and len(RECEIVED) == before + 1 and RECEIVED[-1]["To"] == "marta@exemplo.pt", "com as credenciais iniciais cria a conta; email de confirmação enviado")
    n = Client(base)
    s, r = n.call("POST", "/api/auth/sysadmin-login", {"username": "marta@exemplo.pt", "password": "segura123"})
    check(s == 403 and r.get("unverified"), "antes de confirmar não entra")
    check(a.call("GET", "/api/sys/users")[0] == 200, "até confirmar, as credenciais iniciais continuam a funcionar")
    old_token = last_link("marta@exemplo.pt")
    check(n.call("POST", "/api/auth/resend-confirmation", {"email": "marta@exemplo.pt"})[0] == 200, "reenvia email de confirmação")
    new_token = last_link("marta@exemplo.pt")
    check(new_token != old_token and n.call("GET", f"/confirmar-email?token={old_token}")[0] == 400, "link antigo deixa de valer")
    check(n.call("GET", f"/confirmar-email?token={new_token}")[0] == 200, "link de confirmação ativa a conta")
    check(n.call("GET", f"/confirmar-email?token={new_token}")[0] == 400, "link só pode ser usado uma vez")
    check(Client(base).call("POST", "/api/auth/sysadmin-login", {"username": "administrador", "password": "mestre"})[0] == 401, "depois da confirmação as credenciais iniciais deixam de funcionar")
    check(a.call("GET", "/api/sys/users")[0] == 401, "a sessão aberta com as credenciais iniciais é terminada")
    check(Client(base).call("GET", "/api/auth/sysadmin-setup")[1]["initial_active"] is False, "credenciais iniciais desaparecem do ecrã de entrada")
    check(n.call("POST", "/api/auth/sysadmin-login", {"username": "marta@exemplo.pt", "password": "segura123"})[0] == 200, "a nova conta entra na Administração")
    check(n.call("GET", "/api/sys/users")[0] == 200, "acede às funções de Administração")
    marta = next(x for x in n.call("GET", "/api/sys/users?role=sysadmin")[1]["users"] if x["email"] == "marta@exemplo.pt")
    check(n.call("DELETE", f"/api/sys/users/{marta['id']}")[0] == 400, "não pode remover a própria conta")
    before = len(RECEIVED)
    s, r = n.call("POST", "/api/sys/users", {"name": "Paulo Admin", "email": "paulo@exemplo.pt", "password": "segura123", "role": "sysadmin"})
    check(s == 200 and RECEIVED[-1]["To"] == "paulo@exemplo.pt", "administrador cria outra conta de Administração com confirmação por email")
    check(Client(base).call("POST", "/api/auth/sysadmin-login", {"username": "paulo@exemplo.pt", "password": "segura123"})[0] == 403, "conta nova fica bloqueada até confirmar")
    check(Client(base).call("GET", f"/confirmar-email?token={last_link('paulo@exemplo.pt')}")[0] == 200, "conta nova confirmada")
    check(Client(base).call("POST", "/api/auth/sysadmin-login", {"username": "paulo@exemplo.pt", "password": "segura123"})[0] == 200, "conta nova entra")
    print("Administradores também fazem pedidos e confirmam refeições")
    p = Client(base)
    s, r = p.call("POST", "/api/auth/login", {"email": "paulo@exemplo.pt", "password": "segura123"})
    check(s == 200 and r["role"] == "sysadmin", "administrador entra no ecrã inicial com as mesmas credenciais")
    pk = Client(base)
    s, r = pk.call("POST", "/api/auth/admin-login", {"username": "paulo@exemplo.pt", "password": "segura123"})
    check(s == 200 and r["role"] == "sysadmin", "administrador entra também na área da Cozinha com as suas credenciais")
    check(pk.call("GET", f"/api/admin/day/{today.isoformat()}")[0] == 200 and pk.call("GET", "/api/sys/users")[0] == 200,
          "na Cozinha tem o painel da cozinha e mantém o acesso à Administração")
    check(Client(base).call("POST", "/api/auth/admin-login", {"username": "paulo@exemplo.pt", "password": "errada99"})[0] == 401,
          "palavra-passe errada na Cozinha é recusada")
    sess = p.call("GET", "/api/session")[1]
    check(sess["role"] == "sysadmin" and sess["can_order"] is True, "sessão de administrador pode pedir refeições")
    check(p.call("GET", "/api/sys/users")[0] == 200, "e continua a ter acesso à Administração")
    s, ov = p.call("GET", "/api/me/overview")
    check(s == 200, "administrador vê as ementas")
    lm = next(x for x in ov["upcoming"] if x["meal_date"] == later)
    s, r = p.call("PUT", f"/api/orders/{later}", {"dish_id": lm["menu"]["dishes"]["carne"][1]["id"]})
    check(s == 200 and r["order"]["dish_name"] == "Frango assado" and r["order"]["kind"] == "branca",
          "administrador faz um pedido (carne branca)")
    s, html = k.call("GET", f"/cozinha/lista-pedidos?data={later}")
    check(b"Carne branca" in html, "a lista de pedidos mostra «Carne branca»")
    s, d = k.call("GET", f"/api/admin/orders-list/{later}")
    t = d["totals"]
    check(t["carne"] == t["carne_vermelha"] + t["carne_branca"] + t["carne_outros"] and t["carne_branca"] >= 1,
          "totais separados de carne vermelha e carne branca")
    check(b"box carne'><span>Carne vermelha" in html and b"box carne_branca'><span>Carne branca" in html,
          "a página de impressão tem uma caixa para a carne vermelha e outra (cor própria) para a carne branca")
    with db.session() as conn:
        pid = conn.execute("SELECT id FROM users WHERE email='paulo@exemplo.pt'").fetchone()[0]
        dtoday = db.menu_with_dishes(conn, today.isoformat())["dishes"]["dieta"][0]
        conn.execute("INSERT INTO orders (user_id, meal_date, dish_id, category, dish_name, created_at, updated_at) "
                     "VALUES (?,?,?,?,?,?,?)", (pid, today.isoformat(), dtoday["id"], "dieta", dtoday["name"], timeutil.iso_now(), timeutil.iso_now()))
    s, r = p.call("POST", "/api/checkin")
    check(s == 200 and r["order"]["confirmed_at"], "administrador confirma o seu almoço")
    s, d = k.call("GET", f"/api/admin/day/{today.isoformat()}")
    check(d["confirmed_totals"]["dieta"] == 1, "a cozinha vê a confirmação do administrador (Dieta)")
    # «Sem escolha»: sem reserva, confirma no próprio dia e fica com o que houver
    from server import pdfs as _pdfs

    def _day_orders(day):
        with db.session() as conn:
            return db.day_orders(conn, day)
    with db.session() as conn:
        conn.execute("DELETE FROM orders WHERE user_id = ? AND meal_date = ?", (pid, today.isoformat()))
    check(p.call("GET", "/api/me/overview")[1]["today_no_choice"] is True, "sem reserva hoje: pode confirmar «Sem escolha»")
    s, r = p.call("POST", "/api/checkin/sem-escolha")
    check(s == 200 and r["order"]["category"] == "sem_escolha" and r["order"]["dish_name"] == "Sem escolha"
          and r["order"]["confirmed_at"], "almoço confirmado «Sem escolha»")
    ov = p.call("GET", "/api/me/overview")[1]
    check(ov["today_order"]["category"] == "sem_escolha" and ov["today_no_choice"] is False, "o ecrã mostra a senha «Sem escolha»")
    check(p.call("POST", "/api/checkin/sem-escolha")[0] == 409, "não se confirma «Sem escolha» duas vezes")
    s, d = k.call("GET", f"/api/admin/day/{today.isoformat()}")
    check(d["confirmed_totals"]["sem_escolha"] == 1 and d["confirmed_totals"]["total"] == sum(
        d["confirmed_totals"][c] for c in db.COUNT_CATEGORIES), "a cozinha conta os almoços «Sem escolha» no total")
    ne = [o for o in d["orders"] if o["category"] == "sem_escolha"][0]
    check(k.call("POST", f"/api/admin/orders/{ne['id']}/resend")[0] == 400, "«Sem escolha» não envia email à cozinha")
    lst = orderlist.build(today.isoformat())
    check(lst["totals"]["sem_escolha"] == 1 and any(c.get("sem_escolha") for c in lst["companies"]),
          "lista do dia: «Sem escolha» por empresa")
    check(orderlist.pdf(today.isoformat())[0].startswith(b"%PDF") and orderlist.pdf(today.isoformat(), mono=True)[0].startswith(b"%PDF"),
          "PDF da lista com «Sem escolha»")
    check(_pdfs.confirmations_pdf(today.isoformat(), _day_orders(today.isoformat())).startswith(b"%PDF"), "relatório de confirmados com «Sem escolha»")
    s, ml = p.call("GET", f"/api/sys/meals?de={today.isoformat()}&ate={today.isoformat()}")
    check(s == 200 and ml["totals"]["sem_escolha"] == 1, "lista de refeições da Administração com «Sem escolha»")
    check(p.call("GET", f"/api/sys/meals/pdf?de={today.isoformat()}&ate={today.isoformat()}")[0] == 200, "PDF da lista de refeições com «Sem escolha»")
    # convites no próprio dia, até às 14h30: «Sem escolha», confirmados logo
    import datetime as _dt
    _clock = timeutil.now
    timeutil.now = lambda: _dt.datetime.combine(today, _dt.time(10, 0), tzinfo=timeutil.TZ)
    check(p.call("PUT", f"/api/sys/users/{ana_id}", {"name": ana["name"], "email": ana["email"], "role": "user",
                                                    "active": True, "company": ana["company"], "can_invite": True})[0] == 200,
          "convites ativos outra vez")
    try:
        s, g = u.call("GET", "/api/me/guests")
        hoje = [x for x in g["upcoming"] if x["meal_date"] == today.isoformat()]
        check(hoje and hoje[0]["same_day"] and hoje[0]["open"], "convites: hoje aparece, aberto até às 14h30")
        s, r = u.call("POST", "/api/guests", {"meal_date": today.isoformat(), "guest_name": "Hugo Última Hora"})
        gh = [x for x in r.get("guests", []) if x["guest_name"] == "Hugo Última Hora"]
        check(s == 200 and gh and gh[0]["category"] == "sem_escolha" and gh[0]["confirmed_at"],
              "convite no próprio dia fica «Sem escolha» e confirmado")
        check(u.call("PUT", f"/api/guests/{gh[0]['id']}", {"dish_id": fish_id})[0] == 400, "convidado de hoje não escolhe prato")
        d = k.call("GET", f"/api/admin/day/{today.isoformat()}")[1]
        check(d["confirmed_totals"]["sem_escolha"] == 2, "a cozinha conta o convidado de hoje em «Sem escolha»")
        timeutil.now = lambda: _dt.datetime.combine(today, _dt.time(14, 31), tzinfo=timeutil.TZ)
        check(u.call("POST", "/api/guests", {"meal_date": today.isoformat(), "guest_name": "Tarde Demais"})[0] == 403,
              "depois das 14h30 já não se convida para hoje")
        check(u.call("DELETE", f"/api/guests/{gh[0]['id']}")[0] == 403, "depois das 14h30 o convite de hoje já não se anula")
        g = u.call("GET", "/api/me/guests")[1]
        check(not [x for x in g["upcoming"] if x["meal_date"] == today.isoformat()][0]["open"], "convites de hoje encerrados às 14h30")
    finally:
        timeutil.now = _clock
    # jantares de convidados: sem escolha, até às 14h30 do próprio dia, fora das contas do almoço
    timeutil.now = lambda: _dt.datetime.combine(today, _dt.time(10, 0), tzinfo=timeutil.TZ)
    try:
        g = u.call("GET", "/api/me/guests")[1]
        check(g["dinners"] and g["dinners"][0]["meal_date"] == today.isoformat() and g["dinners"][0]["open"],
              "jantares: hoje aberto até às 14h30")
        before = k.call("GET", f"/api/admin/day/{today.isoformat()}")[1]["confirmed_totals"]["total"]
        s, r = u.call("POST", "/api/guests/jantar", {"meal_date": today.isoformat(), "guest_name": "Jorge Jantar", "company": other})
        check(s == 200 and r["guests"][0]["guest_name"] == "Jorge Jantar", "marca jantar para um convidado")
        jid = r["id"]
        d = k.call("GET", f"/api/admin/day/{today.isoformat()}")[1]
        check(len(d["dinners"]) == 1 and d["dinners"][0]["host_name"] and d["confirmed_totals"]["total"] == before,
              "a cozinha vê o jantar (sem contar nos almoços)")
        lst = orderlist.build(today.isoformat())
        check(len(lst["dinners"]) == 1 and orderlist.pdf(today.isoformat())[0].startswith(b"%PDF"), "jantares na lista de pedidos (PDF)")
        check(u.call("PUT", f"/api/guests/jantar/{jid}", {"company": ana["company"]})[0] == 200, "muda a empresa do jantar")
        sat = today + timedelta(days=(5 - today.weekday()) % 7 or 7)
        check(u.call("POST", "/api/guests/jantar", {"meal_date": sat.isoformat(), "guest_name": "Fim Semana"})[0] == 400,
              "não há jantares ao fim de semana")
        timeutil.now = lambda: _dt.datetime.combine(today, _dt.time(14, 31), tzinfo=timeutil.TZ)
        check(u.call("POST", "/api/guests/jantar", {"meal_date": today.isoformat(), "guest_name": "Tarde"})[0] == 403,
              "depois das 14h30 já não se marca jantar para hoje")
        check(u.call("DELETE", f"/api/guests/jantar/{jid}")[0] == 403, "depois das 14h30 o jantar de hoje já não se anula")
        nxt = timeutil.next_meal_day(today)
        s, r = u.call("POST", "/api/guests/jantar", {"meal_date": nxt.isoformat(), "guest_name": "Amanhã Jantar"})
        check(s == 200 and u.call("DELETE", f"/api/guests/jantar/{r['id']}")[0] == 200, "jantar para o dia seguinte marca-se e anula-se")
        check(u.call("GET", "/api/me/guests")[1]["dinner_total"] == 1, "jantares registados na conta de quem convidou")
    finally:
        timeutil.now = _clock
    check(Client(base).call("GET", "/api/me/overview")[0] == 401, "sem sessão continua sem acesso")
    with db.session() as conn:
        conn.execute("UPDATE users SET active = 0 WHERE id = ?", (pid,))
    check(p.call("GET", "/api/me/overview")[0] == 401, "administrador desativado deixa de poder pedir")
    with db.session() as conn:
        conn.execute("UPDATE users SET active = 1 WHERE id = ?", (pid,))
    # recuperação (python main.py --repor-admin): credenciais iniciais novas, válidas até confirmar outra conta
    ruser, rpass = verify.reset_initial()
    check((Path(work) / "credenciais-iniciais.txt").exists(), "recuperação grava as credenciais iniciais num ficheiro")
    r2 = Client(base)
    check(r2.call("POST", "/api/auth/sysadmin-login", {"username": ruser, "password": rpass})[0] == 200, "recuperação: credenciais iniciais novas funcionam")
    r2.call("POST", "/api/sys/users", {"name": "Rita Admin", "email": "rita@exemplo.pt", "password": "segura123", "role": "sysadmin"})
    check(Client(base).call("GET", f"/confirmar-email?token={last_link('rita@exemplo.pt')}")[0] == 200, "nova conta confirmada")
    check(Client(base).call("POST", "/api/auth/sysadmin-login", {"username": ruser, "password": rpass})[0] == 401, "e as credenciais iniciais voltam a desaparecer")
    check(not (Path(work) / "credenciais-iniciais.txt").exists(), "ficheiro das credenciais iniciais apagado")

    with open(Path(work) / "lista-teste.pdf", "wb") as f:
        f.write(pdf2)
    with open(Path(work) / "teste-impressora.pdf", "wb") as f:
        f.write(tp)
    print("  (PDFs de exemplo em", work + ")")

    with open(Path(work) / "relatorio-teste.pdf", "wb") as f:
        f.write(pdf if isinstance(pdf, bytes) else b"")
    server.should_exit = True
    smtp.shutdown()
    print("\nTodos os testes passaram.")


if __name__ == "__main__":
    main()
