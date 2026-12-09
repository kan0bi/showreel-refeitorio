"""Impressoras da rede: procurar, guardar e imprimir PDFs diretamente a partir do servidor.

Protocolos suportados (sem instalar nada no servidor):
  • IPP (porta 631)  — o padrão das impressoras de rede modernas (IPP Everywhere / AirPrint);
  • RAW / JetDirect (porta 9100) — envia o PDF tal como está (só funciona em impressoras que aceitam PDF direto).
"""
from __future__ import annotations

import http.client
import ipaddress
import socket
import struct
from concurrent.futures import ThreadPoolExecutor

from . import db, timeutil

IPP_PATHS = ("/ipp/print", "/ipp", "/ipp/printer", "/printers/ipp", "/")

SCHEMA = """
CREATE TABLE IF NOT EXISTS printers (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT    NOT NULL,
    host       TEXT    NOT NULL,
    port       INTEGER NOT NULL,
    protocol   TEXT    NOT NULL CHECK (protocol IN ('ipp','raw')),
    path       TEXT    NOT NULL DEFAULT '/ipp/print',
    model      TEXT    NOT NULL DEFAULT '',
    pdf_ok     INTEGER,                      -- 1 aceita PDF, 0 não aceita, NULL desconhecido
    is_default INTEGER NOT NULL DEFAULT 0,
    created_at TEXT    NOT NULL
);
"""


class PrintError(Exception):
    pass


def init(conn) -> None:
    conn.executescript(SCHEMA)


# =========================================================================== IPP (cliente mínimo)

T_OPERATION, T_END = 0x01, 0x03
T_INTEGER, T_ENUM, T_KEYWORD, T_URI, T_CHARSET, T_LANG, T_NAME, T_TEXT, T_MIME = \
    0x21, 0x23, 0x44, 0x45, 0x47, 0x48, 0x42, 0x41, 0x49
OP_PRINT_JOB, OP_GET_PRINTER_ATTRIBUTES = 0x0002, 0x000B


def _attr(tag: int, name: str, value: bytes | str) -> bytes:
    n = name.encode()
    v = value.encode() if isinstance(value, str) else value
    return bytes([tag]) + struct.pack(">H", len(n)) + n + struct.pack(">H", len(v)) + v


def _request(op: int, uri: str, extra: list[bytes]) -> bytes:
    body = struct.pack(">BBHI", 2, 0, op, 1) + bytes([T_OPERATION])
    body += _attr(T_CHARSET, "attributes-charset", "utf-8")
    body += _attr(T_LANG, "attributes-natural-language", "pt-pt")
    body += _attr(T_URI, "printer-uri", uri)
    for e in extra:
        body += e
    return body + bytes([T_END])


def _parse(data: bytes) -> tuple[int, dict[str, list]]:
    if len(data) < 8:
        raise PrintError("Resposta IPP inválida da impressora.")
    status = struct.unpack(">H", data[2:4])[0]
    attrs: dict[str, list] = {}
    i, last = 8, None
    while i < len(data):
        tag = data[i]
        i += 1
        if tag == T_END:
            break
        if tag < 0x10:  # início de um grupo
            continue
        nlen = struct.unpack(">H", data[i:i + 2])[0]
        name = data[i + 2:i + 2 + nlen].decode("utf-8", "replace")
        i += 2 + nlen
        vlen = struct.unpack(">H", data[i:i + 2])[0]
        raw = data[i + 2:i + 2 + vlen]
        i += 2 + vlen
        if tag in (T_INTEGER, T_ENUM) and vlen == 4:
            value = struct.unpack(">i", raw)[0]
        else:
            value = raw.decode("utf-8", "replace")
        if name:
            last = name
            attrs.setdefault(name, []).append(value)
        elif last:
            attrs[last].append(value)
    return status, attrs


def _post(host: str, port: int, path: str, body: bytes, timeout: float) -> bytes:
    conn = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        conn.request("POST", path, body=body, headers={"Content-Type": "application/ipp"})
        resp = conn.getresponse()
        data = resp.read()
        if resp.status != 200:
            raise PrintError(f"A impressora respondeu HTTP {resp.status} em {path}.")
        return data
    except (OSError, http.client.HTTPException) as exc:
        raise PrintError(f"Sem resposta da impressora {host}:{port} ({exc}).") from exc
    finally:
        conn.close()


def ipp_info(host: str, port: int = 631, path: str | None = None, timeout: float = 3) -> dict:
    """Pergunta à impressora o nome, modelo e formatos aceites. Experimenta os caminhos IPP habituais."""
    last_error = None
    for p in ([path] if path else IPP_PATHS):
        uri = f"ipp://{host}:{port}{p}"
        req = b"".join([
            _attr(T_KEYWORD, "requested-attributes", "printer-name"),
            _attr(T_KEYWORD, "", "printer-make-and-model"),
            _attr(T_KEYWORD, "", "document-format-supported"),
            _attr(T_KEYWORD, "", "printer-state"),
        ])
        try:
            status, attrs = _parse(_post(host, port, p, _request(OP_GET_PRINTER_ATTRIBUTES, uri, [req]), timeout))
        except PrintError as exc:
            last_error = exc
            continue
        if status >= 0x0100:
            last_error = PrintError(f"A impressora recusou o pedido (código IPP 0x{status:04x}).")
            continue
        formats = [str(x).lower() for x in attrs.get("document-format-supported", [])]
        return {
            "path": p,
            "name": (attrs.get("printer-name") or [""])[0],
            "model": (attrs.get("printer-make-and-model") or [""])[0],
            "pdf_ok": ("application/pdf" in formats) if formats else None,
            "formats": formats,
        }
    raise last_error or PrintError("A impressora não respondeu por IPP.")


T_JOB = 0x02


def ipp_print(host: str, port: int, path: str, pdf: bytes, job_name: str, timeout: float = 30,
              color: bool | None = None) -> None:
    """color=False pede «preto e branco» (print-color-mode=monochrome); color=True pede cores;
    None deixa a predefinição da impressora. Se a impressora não conhecer o atributo, ignora-o."""
    uri = f"ipp://{host}:{port}{path}"
    extra = [
        _attr(T_NAME, "requesting-user-name", "refeitorio"),
        _attr(T_NAME, "job-name", job_name[:100]),
        _attr(T_MIME, "document-format", "application/pdf"),
    ]
    if color is not None:
        extra.append(bytes([T_JOB]) + _attr(T_KEYWORD, "print-color-mode", "color" if color else "monochrome"))
    req = _request(OP_PRINT_JOB, uri, extra)
    status, attrs = _parse(_post(host, port, path, req + pdf, timeout))
    if status >= 0x0100:
        msg = (attrs.get("status-message") or [""])[0]
        if status == 0x040A:
            raise PrintError("A impressora não aceita PDF diretamente (formato não suportado).")
        raise PrintError(f"A impressora recusou o trabalho (código IPP 0x{status:04x}{': ' + msg if msg else ''}).")


def raw_print(host: str, port: int, pdf: bytes, timeout: float = 30) -> None:
    try:
        with socket.create_connection((host, port), timeout=timeout) as s:
            s.sendall(pdf)
    except OSError as exc:
        raise PrintError(f"Não foi possível ligar à impressora {host}:{port} ({exc}).") from exc


# =========================================================================== procurar na rede

def local_ip() -> str:
    """Endereço IPv4 do servidor na rede local."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("192.0.2.1", 9))  # não envia nada; só escolhe a interface de saída
            return s.getsockname()[0]
        except OSError:
            return "127.0.0.1"


def default_network() -> str:
    ip = local_ip()
    return str(ipaddress.ip_network(f"{ip}/24", strict=False))


def _open(host: str, port: int, timeout: float) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def scan(network: str | None = None, ipp_port: int = 631, raw_port: int = 9100, timeout: float = 0.5) -> dict:
    """Procura impressoras numa rede (máx. 1024 endereços). Devolve a rede e as impressoras encontradas."""
    try:
        net = ipaddress.ip_network((network or default_network()).strip(), strict=False)
    except ValueError:
        raise PrintError("Rede inválida. Use por exemplo 192.168.1.0/24.")
    if net.version != 4 or net.num_addresses > 1024:
        raise PrintError("Indique uma rede IPv4 com no máximo 1024 endereços (ex.: 192.168.1.0/24).")
    hosts = [str(h) for h in (net.hosts() if net.num_addresses > 2 else net)]
    checks = [(h, p) for h in hosts for p in (ipp_port, raw_port)]
    with ThreadPoolExecutor(max_workers=128) as pool:
        results = list(pool.map(lambda hp: (hp, _open(hp[0], hp[1], timeout)), checks))
    found: dict[str, dict] = {}
    for (host, port), ok in results:
        if ok:
            found.setdefault(host, {"host": host, "ipp": False, "raw": False})["ipp" if port == ipp_port else "raw"] = True
    printers = []
    for host, f in sorted(found.items(), key=lambda kv: ipaddress.ip_address(kv[0])):
        item = {"host": host, "name": "", "model": "", "pdf_ok": None,
                "protocol": "ipp" if f["ipp"] else "raw", "port": ipp_port if f["ipp"] else raw_port,
                "path": "/ipp/print", "ipp": f["ipp"], "raw": f["raw"]}
        if f["ipp"]:
            try:
                info = ipp_info(host, ipp_port, timeout=2)
                item.update(name=info["name"], model=info["model"], pdf_ok=info["pdf_ok"], path=info["path"])
            except PrintError:
                if not f["raw"]:
                    continue  # porta 631 aberta mas não é uma impressora (ex.: outro serviço)
                item.update(protocol="raw", port=raw_port)
        if not item["name"]:
            try:
                item["name"] = socket.gethostbyaddr(host)[0].split(".")[0]
            except OSError:
                item["name"] = f"Impressora {host}"
        printers.append(item)
    return {"network": str(net), "printers": printers}


# =========================================================================== impressoras guardadas

def list_saved() -> list[dict]:
    with db.session() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM printers ORDER BY is_default DESC, name").fetchall()]


def get(printer_id: int | None) -> dict:
    with db.session() as conn:
        if printer_id:
            row = conn.execute("SELECT * FROM printers WHERE id = ?", (printer_id,)).fetchone()
        else:
            row = conn.execute("SELECT * FROM printers ORDER BY is_default DESC, id LIMIT 1").fetchone()
    if not row:
        raise PrintError("Ainda não há impressora de rede configurada (Administração → Impressora).")
    return dict(row)


def add(name: str, host: str, port: int, protocol: str, path: str = "/ipp/print") -> dict:
    host = host.strip()
    if not host:
        raise PrintError("Indique o endereço (IP) da impressora.")
    if protocol not in ("ipp", "raw"):
        raise PrintError("Protocolo inválido.")
    model, pdf_ok = "", None
    if protocol == "ipp":
        info = ipp_info(host, port, path or None)  # confirma que a impressora responde
        path, model, pdf_ok = info["path"], info["model"], info["pdf_ok"]
        name = name.strip() or info["name"] or model or host
    elif not _open(host, port, 3):
        raise PrintError(f"Nada responde em {host}:{port}. Confirme o IP e se a impressora está ligada.")
    with db.session() as conn:
        first = conn.execute("SELECT COUNT(*) FROM printers").fetchone()[0] == 0
        pid = conn.execute(
            "INSERT INTO printers (name, host, port, protocol, path, model, pdf_ok, is_default, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            ((name.strip() or host)[:80], host, port, protocol, path or "/", model[:120],
             None if pdf_ok is None else int(pdf_ok), int(first), timeutil.iso_now())).lastrowid
    return get(pid)


def set_default(printer_id: int) -> None:
    with db.session() as conn:
        conn.execute("UPDATE printers SET is_default = CASE WHEN id = ? THEN 1 ELSE 0 END", (printer_id,))


def remove(printer_id: int) -> None:
    with db.session() as conn:
        was_default = conn.execute("SELECT is_default FROM printers WHERE id = ?", (printer_id,)).fetchone()
        conn.execute("DELETE FROM printers WHERE id = ?", (printer_id,))
        if was_default and was_default[0]:
            conn.execute("UPDATE printers SET is_default = 1 WHERE id = (SELECT id FROM printers ORDER BY id LIMIT 1)")


def print_pdf(pdf: bytes, job_name: str, printer_id: int | None = None, color: bool | None = None) -> dict:
    """Envia um PDF para a impressora indicada (ou a predefinida). Devolve a impressora usada.
    color: ver ipp_print (no RAW / 9100 só conta o próprio PDF, que já vem a preto e branco)."""
    p = get(printer_id)
    if p["protocol"] == "ipp":
        ipp_print(p["host"], p["port"], p["path"], pdf, job_name, color=color)
    else:
        raw_print(p["host"], p["port"], pdf)
    return p
