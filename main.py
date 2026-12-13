"""SHOWREEL REFEITORIO — ponto de entrada.

    python main.py                       inicia o servidor (http://0.0.0.0:8000)
    python main.py --port 8080           muda a porta
    python main.py --demo                modo de teste: dados fictícios e abre o browser em http://localhost:8000
    python main.py --screenshot ecra.png arranca com dados de demonstração, fotografa o ecrã e termina
"""
from __future__ import annotations

import argparse
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(APP_DIR))


def load_dotenv(path: Path) -> None:
    """Lê o ficheiro .env (quando a app corre fora do Docker). Não substitui variáveis já definidas."""
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        os.environ.setdefault(key, value)


def ensure_dependencies() -> None:
    """Se as bibliotecas não estiverem instaladas, tenta o ambiente local app/.venv."""
    try:
        import fastapi  # noqa: F401
        import fpdf  # noqa: F401
        import uvicorn  # noqa: F401
        return
    except ImportError:
        pass
    venv_python = APP_DIR / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if venv_python.exists() and Path(sys.executable).resolve() != venv_python.resolve():
        result = subprocess.call([str(venv_python), str(Path(__file__).resolve()), *sys.argv[1:]])
        sys.exit(result)
    sys.stderr.write("Faltam bibliotecas. Instale com:  pip install -r requirements.txt\n")
    sys.exit(1)


# --------------------------------------------------------------------------- servidor

def serve(host: str, port: int) -> None:
    import uvicorn
    uvicorn.run("server.app:app", host=host, port=port, proxy_headers=True,
                forwarded_allow_ips="*", log_level="info")


# --------------------------------------------------------------------------- fotografia do ecrã

def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _find_browser() -> str | None:
    candidates = [
        os.environ.get("SCREENSHOT_BROWSER", ""),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    ]
    for c in candidates:
        if c and Path(c).exists():
            return c
    for name in ("chromium", "chromium-browser", "google-chrome", "microsoft-edge", "msedge", "chrome"):
        found = shutil.which(name)
        if found:
            return found
    return None


def _seed_demo() -> None:
    """Dados fictícios só para a fotografia (base de dados temporária)."""

    from datetime import timedelta

    from server import db, security, timeutil

    db.init()
    today = timeutil.today()
    now_iso = timeutil.iso_now()
    # só há almoços em dias úteis (sem fins de semana nem feriados)
    day0 = today if timeutil.is_meal_day(today) else timeutil.next_meal_day(today)
    day1 = timeutil.next_meal_day(day0)
    day2 = timeutil.next_meal_day(day1)
    menus = {  # 2 pratos de carne, 1 de peixe, 1 vegan, 1 de dieta
        day0: (["Bifinhos de vitela com cogumelos", "Frango assado com batata a murro"], ["Bacalhau com grão e ovo"],
               ["Lasanha de legumes"], ["Peito de peru grelhado com legumes cozidos"]),
        day1: (["Febras de porco com migas", "Bife de peru grelhado com arroz de legumes"],
               ["Filetes de pescada com arroz de tomate"],
               ["Caril de grão com arroz basmati"], ["Pescada cozida com batata e brócolos"]),
        day2: (["Rojões com batata cozida", "Frango de caril"], ["Salmão no forno com legumes salteados"],
               ["Hambúrguer de feijão preto com salada"], ["Frango grelhado com salada verde"]),
    }
    # ementas das últimas semanas (para experimentar «Repetir uma ementa anterior»)
    past = [
        (["Cozido à portuguesa", "Peru estufado com ervilhas"], ["Polvo à lagareiro"],
         ["Empadão de lentilhas"], ["Robalo grelhado com legumes"]),
        (["Bitoque com ovo e batata frita", "Frango de churrasco"], ["Bacalhau à Brás"],
         ["Tofu salteado com legumes"], ["Peito de frango cozido com arroz"]),
        (["Carne de porco à alentejana", "Esparguete à bolonhesa de peru"], ["Caldeirada de peixe"],
         ["Feijoada vegetariana"], ["Pescada no vapor com legumes"]),
        (["Bochechas de porco estufadas", "Coxas de frango no forno"], ["Lombos de salmão grelhados"],
         ["Risotto de cogumelos"], ["Omelete de claras com salada"]),
    ]
    d = today
    for cats in (past * 3)[:10]:
        d = d - timedelta(days=1)
        while not timeutil.is_meal_day(d):
            d = d - timedelta(days=1)
        menus[d] = cats
    with db.session() as conn:
        users = [("Ana Martins", "ana@exemplo.pt", "Showreel", "🎬"), ("Bruno Costa", "bruno@exemplo.pt", "Nova Imagem", ""),
                 ("Carla Sousa", "carla@exemplo.pt", "Light Film", "🌻"), ("Duarte Lopes", "duarte@exemplo.pt", "Showreel", "")]
        ids = []
        for name, email, company, emoji in users:
            ids.append(conn.execute("INSERT INTO users (name, email, password_hash, created_at, company, avatar_emoji) "
                                    "VALUES (?,?,?,?,?,?)",
                                    (name, email, security.hash_password("demo1234"), now_iso, company, emoji)).lastrowid)
        conn.execute("INSERT INTO users (name, email, password_hash, created_at, role) VALUES (?,?,?,?,'kitchen')",
                     ("Rui Chefe", "rui@exemplo.pt", security.hash_password("demo1234"), now_iso))
        # conta de Administração (confirmada) — também pode pedir e confirmar refeições
        conn.execute("INSERT INTO users (name, email, password_hash, created_at, role, company, avatar_emoji) "
                     "VALUES (?,?,?,?,'sysadmin','Showreel','🛡️')",
                     ("Sofia Admin", "admin@exemplo.pt", security.hash_password("demo1234"), now_iso))
        # no modo de teste as credenciais iniciais (administrador / demo) continuam a funcionar
        conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('initial_admin_force', '1')")
        conn.execute("INSERT INTO email_recipients (name, email, created_at) VALUES (?,?,?)",
                     ("Cozinha", "cozinha@exemplo.pt", now_iso))
        dish_ids: dict = {}
        for day, cats in menus.items():
            menu_id = conn.execute("INSERT INTO menus (meal_date, notes, created_at, updated_at) VALUES (?,?,?,?)",
                                   (day.isoformat(), "Sopa do dia e fruta incluídas." if day == day1 else "",
                                    now_iso, now_iso)).lastrowid
            for cat, names in zip(db.CATEGORIES, cats):
                for pos, name in enumerate(names):
                    kind = db.MEAT_KINDS[pos] if cat == "carne" else ""   # 1.º carne vermelha, 2.º carne branca
                    dish_ids[(day, cat, pos)] = (conn.execute(
                        "INSERT INTO dishes (menu_id, category, kind, name, position) VALUES (?,?,?,?,?)",
                        (menu_id, cat, kind, name, pos)).lastrowid, name, kind)
        demo_orders = [
            (ids[0], day0, "peixe", None),
            (ids[1], day0, "carne", now_iso),
            (ids[2], day0, "vegan", now_iso),
            (ids[3], day0, "dieta", None),
            (ids[0], day1, "carne", None),
        ]
        # convites: a Ana pode convidar (ativado pela Administração) e já tem um convidado
        conn.execute("UPDATE users SET can_invite = 1 WHERE id = ?", (ids[0],))
        gdid, gname, gkind = dish_ids[(day1, "peixe", 0)]
        conn.execute("INSERT INTO guest_orders (host_user_id, meal_date, guest_name, dish_id, category, dish_kind, dish_name, "
                     "created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                     (ids[0], day1.isoformat(), "Carlos Visita", gdid, "peixe", gkind, gname, now_iso, now_iso))
        for uid, day, cat, confirmed in demo_orders:
            did, name, kind = dish_ids[(day, cat, 0)]
            conn.execute("INSERT INTO orders (user_id, meal_date, dish_id, category, dish_kind, dish_name, created_at, "
                         "updated_at, confirmed_at, email_status) VALUES (?,?,?,?,?,?,?,?,?, 'enviado')",
                         (uid, day.isoformat(), did, cat, kind, name, now_iso, now_iso, confirmed))


def demo(port: int, open_browser: bool) -> None:
    """Modo de teste no browser: dados fictícios novos a cada arranque, sem envio de emails."""
    demo_dir = APP_DIR / "data-demo"
    shutil.rmtree(demo_dir, ignore_errors=True)
    os.environ.update({
        "DATA_DIR": str(demo_dir), "SHOWREEL_DEMO": "1", "ADMIN_USER": "cozinha", "ADMIN_PASS": "demo",
        "SYSADMIN_USER": "administrador", "SYSADMIN_PASS": "demo",
        "SMTP_HOST": "", "KITCHEN_EMAIL": "",
    })
    _seed_demo()
    url = f"http://localhost:{port}/"
    print("\n" + "=" * 64)
    print("  SHOWREEL REFEITORIO — MODO DE TESTE")
    print(f"  Abra no browser:  {url}")
    print("  Colaborador:      ana@exemplo.pt  /  demo1234")
    print("  Cozinha:          cozinha  /  demo")
    print("  Administração:    administrador  /  demo   (ou admin@exemplo.pt / demo1234, que também faz pedidos)")
    print("  Os emails não são enviados (os PDFs ficam na pasta data-demo).")
    print("  Para terminar, feche esta janela ou carregue Ctrl+C.")
    print("=" * 64 + "\n")
    if open_browser:
        import webbrowser
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    serve("127.0.0.1", port)


def _fallback_picture(out: Path) -> None:
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (1280, 860), (244, 241, 234))
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, 1280, 70], fill=(17, 19, 24))
    d.rectangle([0, 70, 1280, 78], fill=(245, 183, 0))
    d.text((24, 26), "SHOWREEL  REFEITORIO", fill=(255, 255, 255))
    d.text((24, 120), "Nenhum browser encontrado para fotografar a interface.", fill=(17, 19, 24))
    img.save(out)


def screenshot(out: Path, width: int, height: int, profile: str = "user", route: str = "") -> int:
    work = Path(tempfile.mkdtemp(prefix="refeitorio-shot-"))
    os.environ.update({
        "DATA_DIR": str(work / "data"), "SHOWREEL_DEMO": "1", "ADMIN_PASS": "demo",
        "SYSADMIN_PASS": "demo", "SMTP_HOST": "", "KITCHEN_EMAIL": "", "SECRET_KEY": "demo-screenshot-key",
    })
    import uvicorn

    _seed_demo()
    from server.app import app

    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            urllib.request.urlopen(base + "/healthz", timeout=1)
            break
        except OSError:
            time.sleep(0.1)

    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        out.unlink()
    browser = _find_browser()
    code = 0
    if browser:
        cmd = [browser, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
               "--hide-scrollbars", "--force-device-scale-factor=1", "--disable-extensions",
               f"--user-data-dir={work / 'browser'}", f"--window-size={width},{height}",
               "--virtual-time-budget=8000", f"--screenshot={out}", f"{base}/_demo/entrar?perfil={profile}&ir={route}"]
        try:
            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=90)
        except subprocess.TimeoutExpired:
            pass
    if not out.exists():
        _fallback_picture(out)
        code = 0 if browser is None else 2
    server.should_exit = True
    thread.join(timeout=5)
    shutil.rmtree(work, ignore_errors=True)
    print(f"Fotografia guardada em {out}")
    return code


def main() -> None:
    parser = argparse.ArgumentParser(description="SHOWREEL REFEITORIO")
    parser.add_argument("--host", default=None, help="endereço (predefinição 0.0.0.0)")
    parser.add_argument("--port", type=int, default=None, help="porta (predefinição 8000)")
    parser.add_argument("--screenshot", metavar="FICHEIRO.png", help="fotografa o ecrã e termina")
    parser.add_argument("--size", default="1280x860", help="tamanho da fotografia, ex.: 1280x860 ou 430x930")
    parser.add_argument("--perfil", choices=["user", "admin", "sysadmin", "login"], default="user", help="ecrã a fotografar")
    parser.add_argument("--rota", default="", help="ecrã a abrir na fotografia, ex.: /admin/email")
    parser.add_argument("--demo", action="store_true", help="modo de teste no browser com dados fictícios")
    parser.add_argument("--sem-browser", action="store_true", help="no modo de teste, não abrir o browser")
    parser.add_argument("--repor-admin", action="store_true",
                        help="gera credenciais iniciais de Administração novas (para recuperar o acesso) e termina")
    args = parser.parse_args()

    ensure_dependencies()
    if args.screenshot:
        w, h = (int(x) for x in args.size.lower().split("x"))
        sys.exit(screenshot(Path(args.screenshot).resolve(), w, h, args.perfil, args.rota))
    if args.repor_admin:
        load_dotenv(APP_DIR / ".env")
        from server import db, verify
        db.init()
        user, password = verify.reset_initial()
        print("Credenciais iniciais de Administração (válidas até confirmar uma nova conta de Administração):")
        print(f"  Utilizador:    {user}")
        print(f"  Palavra-passe: {password}")
        return
    if args.demo:
        demo(args.port or 8000, open_browser=not args.sem_browser)
        return

    load_dotenv(APP_DIR / ".env")
    host = args.host or os.environ.get("HOST", "0.0.0.0")
    port = args.port or int(os.environ.get("PORT", "8000"))
    serve(host, port)


if __name__ == "__main__":
    main()
