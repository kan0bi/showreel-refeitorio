"""Geração de PDFs (fpdf2): comprovativo de pedido e relatório de confirmados (A4)."""
from __future__ import annotations

import io
import re
from datetime import date

from fpdf import FPDF
from fpdf.enums import XPos, YPos

from . import config, db, timeutil
from .db import CATEGORIES, CATEGORY_LABELS, COUNT_CATEGORIES, NO_CHOICE, dish_label

DARK = (17, 19, 24)
ACCENT = (245, 183, 0)
GREY = (110, 114, 124)
LIGHT = (243, 244, 246)
CAT_COLORS = {"carne": (192, 57, 43), "peixe": (31, 111, 178), "vegan": (46, 139, 87), "dieta": (142, 68, 173),
              NO_CHOICE: (100, 106, 118)}
# cores das caixas de totais (a carne branca tem cor própria)
BOX_COLORS = {**CAT_COLORS, "carne_branca": (217, 119, 6)}

_REPLACEMENTS = {
    "–": "-", "—": "-", "‘": "'", "’": "'", "“": '"',
    "”": '"', "…": "...", "€": "EUR", "•": "-", " ": " ",
}


def _total_boxes(pdf: FPDF, tot: dict, total: int, height: float = 20) -> None:
    """Caixas coloridas: Carne vermelha, Carne branca, Peixe, Vegan, Dieta e Total (largura útil de 180 mm)."""
    items = [(label, tot.get(key, 0), BOX_COLORS[css], db.box_note(tot, key)) for key, label, css in db.boxes_for(tot)]
    items.append(("Total", total, DARK, ""))
    gap = 3
    w = (180 - gap * (len(items) - 1)) / len(items)
    y = pdf.get_y()
    for i, (label, value, color, note) in enumerate(items):
        x = 15 + i * (w + gap)
        pdf.set_fill_color(*color)
        pdf.rect(x, y, w, height, style="F")
        pdf.set_text_color(255, 255, 255)
        size = 8.5
        pdf.set_font("Helvetica", "", size)
        while pdf.get_string_width(t(label.upper())) > w - 2 and size > 6:
            size -= 0.5
            pdf.set_font("Helvetica", "", size)
        pdf.set_xy(x, y + 2)
        pdf.cell(w, 5, t(label.upper()), align="C")
        pdf.set_xy(x, y + 7)
        pdf.set_font("Helvetica", "B", 18)
        pdf.cell(w, 10, str(value), align="C")
        if note:
            pdf.set_xy(x, y + height - 4.5)
            pdf.set_font("Helvetica", "", 5.5)
            pdf.cell(w, 3, t(f"+{tot.get('carne_outros', 0)} sem tipo"), align="C")
    pdf.set_xy(15, y + height + 4)
    pdf.set_text_color(*DARK)


def t(text: object) -> str:
    """As fontes base do PDF usam Latin-1 (cobre todo o português).
    Emojis e outros símbolos (ex.: nomes «Ana 🎬», pratos «Sopa 🍲») são retirados em vez de aparecerem como «?»."""
    s = str(text if text is not None else "")
    for a, b in _REPLACEMENTS.items():
        s = s.replace(a, b)
    kept = "".join(ch for ch in s if ord(ch) < 256)
    if kept != s:  # tirou-se algum emoji: arruma os espaços que ficaram (sem mexer no texto normal)
        kept = re.sub(r"(?<=\S) {2,}(?=\S)", " ", kept).rstrip()
        if s and ord(s[0]) >= 256:
            kept = kept.lstrip()
    return kept


LOGO_FILE = config.STATIC_DIR / "img" / "logo-gni-claro.png"
LOGO_DARK_FILE = config.STATIC_DIR / "img" / "logo-gni.png"
LOGO_RATIO = 596 / 200  # largura / altura do logótipo


def _grey(r: int, g: int, b: int, limit: int) -> int:
    """Tom de cinzento de uma cor. Cores fortes (categorias, amarelo) ficam no máximo em «limit»,
    para o texto branco por cima continuar legível; os cinzentos mantêm-se."""
    level = round(0.299 * r + 0.587 * g + 0.114 * b)
    return level if max(r, g, b) - min(r, g, b) < 24 else min(level, limit)


def _mono_logo():
    """Logótipo escuro (para fundo branco) convertido para tons de cinzento."""
    from PIL import Image
    im = Image.open(LOGO_DARK_FILE).convert("RGBA")
    grey = im.convert("L").point(lambda v: int(v * 0.55))  # mais escuro, para sair bem no papel
    out = Image.merge("LA", (grey, im.getchannel("A")))
    buf = io.BytesIO()
    out.save(buf, format="PNG")
    buf.seek(0)
    return buf


class BrandedPDF(FPDF):
    def __init__(self, title: str, mono: bool = False):
        super().__init__(orientation="P", unit="mm", format="A4")
        self.mono = mono  # preto e branco (impressão sem cor)
        self.doc_title = title
        self.set_auto_page_break(auto=True, margin=18)
        self.set_margins(15, 15, 15)
        self.set_title(t(f"Grupo Nova Imagem Refeitório - {title}"))
        self.set_author(t("Grupo Nova Imagem Refeitório"))

    # em preto e branco, todas as cores passam a tons de cinzento (sem gastar tinta de cor)
    def set_fill_color(self, r, g=-1, b=-1):
        if self.mono and g != -1:
            r = g = b = _grey(r, g, b, 95)
        super().set_fill_color(r, g, b)

    def set_text_color(self, r, g=-1, b=-1):
        if self.mono and g != -1:
            r = g = b = _grey(r, g, b, 60)
        super().set_text_color(r, g, b)

    def set_draw_color(self, r, g=-1, b=-1):
        if self.mono and g != -1:
            r = g = b = _grey(r, g, b, 40)
        super().set_draw_color(r, g, b)

    def header(self):
        if self.mono:
            return self._header_mono()
        self.set_fill_color(*DARK)
        self.rect(0, 0, 210, 26, style="F")
        self.set_fill_color(*ACCENT)
        self.rect(0, 26, 210, 1.6, style="F")
        # logótipo do Grupo Nova Imagem + «REFEITÓRIO» à frente
        logo_h = 15
        logo_w = logo_h * LOGO_RATIO
        if LOGO_FILE.exists():
            self.image(str(LOGO_FILE), x=15, y=5.5, h=logo_h)
        x = 15 + logo_w + 5
        self.set_draw_color(*ACCENT)
        self.set_line_width(0.6)
        self.line(x, 7, x, 19)
        self.set_xy(x + 4, 7)
        self.set_text_color(*ACCENT)
        self.set_font("Helvetica", "B", 16)
        self.set_char_spacing(2)
        self.cell(0, 7, t("REFEITÓRIO"), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.set_char_spacing(0)
        self.set_xy(x + 4, 14.5)
        self.set_text_color(200, 203, 210)
        self.set_font("Helvetica", "", 9)
        self.cell(0, 5, t(self.doc_title))
        self.set_y(34)
        self.set_text_color(*DARK)

    def _header_mono(self):
        """Cabeçalho para preto e branco: fundo branco (sem a faixa escura), logótipo escuro e uma linha."""
        logo_h = 15
        logo_w = logo_h * LOGO_RATIO
        if LOGO_DARK_FILE.exists():
            self.image(_mono_logo(), x=15, y=5.5, h=logo_h)
        x = 15 + logo_w + 5
        self.set_draw_color(*DARK)
        self.set_line_width(0.6)
        self.line(x, 7, x, 19)
        self.set_xy(x + 4, 7)
        self.set_text_color(*DARK)
        self.set_font("Helvetica", "B", 16)
        self.set_char_spacing(2)
        self.cell(0, 7, t("REFEITÓRIO"), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.set_char_spacing(0)
        self.set_xy(x + 4, 14.5)
        self.set_text_color(*GREY)
        self.set_font("Helvetica", "", 9)
        self.cell(0, 5, t(self.doc_title))
        self.set_line_width(0.4)
        self.line(15, 26, 195, 26)
        self.set_y(34)
        self.set_text_color(*DARK)

    def footer(self):
        self.set_y(-12)
        self.set_font("Helvetica", "", 8)
        self.set_text_color(*GREY)
        self.cell(0, 5, t(f"Gerado em {timeutil.now().strftime('%d/%m/%Y %H:%M')}"), align="L")
        self.set_x(15)
        self.cell(0, 5, t(f"Página {self.page_no()}/{{nb}}"), align="R")


def _field(pdf: FPDF, label: str, value: str, highlight: bool = False):
    pdf.set_font("Helvetica", "", 10)
    pdf.set_text_color(*GREY)
    pdf.cell(55, 11, t(label), border="B", new_x=XPos.RIGHT)
    pdf.set_text_color(*DARK)
    pdf.set_font("Helvetica", "B", 13 if highlight else 11)
    pdf.multi_cell(0, 11, t(value), border="B", new_x=XPos.LMARGIN, new_y=YPos.NEXT)


def order_pdf(order: dict, action: str = "Novo pedido") -> bytes:
    """Comprovativo enviado à cozinha sempre que um colaborador submete/altera o pedido."""
    meal = date.fromisoformat(order["meal_date"])
    pdf = BrandedPDF("Pedido de refeição")
    pdf.alias_nb_pages()
    pdf.add_page()

    pdf.set_font("Helvetica", "B", 20)
    pdf.cell(0, 10, t("Pedido de refeição"), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_font("Helvetica", "", 11)
    pdf.set_text_color(*GREY)
    pdf.cell(0, 7, t(f"{action}  |  Pedido n.º {order['id']}"), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.ln(4)

    cat = order["category"]
    color = CAT_COLORS.get(cat, DARK)
    pdf.set_fill_color(*color)
    pdf.set_text_color(255, 255, 255)
    pdf.set_font("Helvetica", "B", 14)
    pdf.cell(0, 12, t(f"  {dish_label(cat, order.get('kind', '')).upper()}  -  {order['dish_name']}"),
             fill=True, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.ln(4)

    _field(pdf, "Nome do colaborador", order["user_name"], highlight=True)
    _field(pdf, "Empresa", order.get("company") or "—")
    _field(pdf, "Email", order.get("user_email", ""))
    _field(pdf, "Data da refeição", f"{timeutil.long_date(meal)} ({timeutil.short_date(meal)})")
    _field(pdf, "Categoria", dish_label(cat, order.get("kind", "")))
    _field(pdf, "Prato escolhido", order["dish_name"], highlight=True)
    _field(pdf, "Hora do registo", timeutil.fmt_datetime(order["updated_at"]))
    if order.get("created_at") and order["created_at"] != order["updated_at"]:
        _field(pdf, "Primeiro registo", timeutil.fmt_datetime(order["created_at"]))

    pdf.ln(8)
    pdf.set_font("Helvetica", "", 9)
    pdf.set_text_color(*GREY)
    deadline = timeutil.deadline_for(meal)
    pdf.multi_cell(0, 5, t(
        "Documento gerado automaticamente pela aplicação Grupo Nova Imagem Refeitório. "
        f"Pedidos e alterações aceites até {deadline.strftime('%d/%m/%Y às %Hh%M')}."
    ))
    return bytes(pdf.output())


def confirmations_pdf(meal_date: str, orders: list[dict]) -> bytes:
    """Relatório final: colaboradores que confirmaram presença + totais por categoria."""
    meal = date.fromisoformat(meal_date)
    confirmed = [o for o in orders if o["confirmed_at"]]
    pending = [o for o in orders if not o["confirmed_at"]]
    counts = {c: sum(1 for o in confirmed if o["category"] == c) for c in COUNT_CATEGORIES}

    pdf = BrandedPDF("Relatório de almoços confirmados")
    pdf.alias_nb_pages()
    pdf.add_page()

    pdf.set_font("Helvetica", "B", 20)
    pdf.cell(0, 10, t("Almoços confirmados"), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_font("Helvetica", "", 12)
    pdf.set_text_color(*GREY)
    pdf.cell(0, 7, t(timeutil.long_date(meal).capitalize()), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.ln(4)

    # Caixas de totais
    _total_boxes(pdf, {**counts, **db.meat_counts(confirmed)}, len(confirmed), height=22)

    # Tabela
    cols = [("N.º", 10), ("Nome", 48), ("Empresa", 26), ("Categoria", 22), ("Prato", 56), ("Confirmou", 18)]

    def table_header():
        pdf.set_fill_color(*DARK)
        pdf.set_text_color(255, 255, 255)
        pdf.set_font("Helvetica", "B", 10)
        for label, w in cols:
            pdf.cell(w, 8, t(label), fill=True, new_x=XPos.RIGHT)
        pdf.ln(8)

    table_header()
    pdf.set_font("Helvetica", "", 10)
    if not confirmed:
        pdf.set_text_color(*GREY)
        pdf.cell(180, 10, t("Ainda não há almoços confirmados para este dia."), border="B",
                 new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    for i, o in enumerate(confirmed, start=1):
        if pdf.get_y() > 270:
            pdf.add_page()
            table_header()
            pdf.set_font("Helvetica", "", 10)
        fill = i % 2 == 0
        pdf.set_fill_color(*LIGHT)
        pdf.set_text_color(*DARK)
        pdf.cell(10, 8, str(i), fill=fill, new_x=XPos.RIGHT)
        pdf.cell(48, 8, _clip(pdf, o["user_name"], 46), fill=fill, new_x=XPos.RIGHT)
        pdf.cell(26, 8, _clip(pdf, o.get("company") or "-", 24), fill=fill, new_x=XPos.RIGHT)
        pdf.set_text_color(*CAT_COLORS.get(o["category"], DARK))
        pdf.set_font("Helvetica", "B", 10)
        pdf.cell(22, 8, t(dish_label(o["category"], o.get("kind", ""))), fill=fill, new_x=XPos.RIGHT)
        pdf.set_font("Helvetica", "", 10)
        pdf.set_text_color(*DARK)
        pdf.cell(56, 8, _clip(pdf, o["dish_name"], 54), fill=fill, new_x=XPos.RIGHT)
        pdf.cell(18, 8, timeutil.fmt_time(o["confirmed_at"]), fill=fill, new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    # Totais por categoria e prato
    pdf.ln(6)
    pdf.set_font("Helvetica", "B", 12)
    pdf.set_text_color(*DARK)
    pdf.cell(0, 8, t("Totais por categoria e prato"), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_font("Helvetica", "", 10)
    for c in COUNT_CATEGORIES:
        if c == NO_CHOICE and not counts[c]:
            continue
        per_dish: dict[str, int] = {}
        for o in confirmed:
            if o["category"] == c:
                per_dish[o["dish_name"]] = per_dish.get(o["dish_name"], 0) + 1
        pdf.set_font("Helvetica", "B", 10)
        pdf.set_text_color(*CAT_COLORS.get(c, DARK))
        pdf.cell(0, 7, t(f"{CATEGORY_LABELS[c]}: {counts[c]}"), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        pdf.set_font("Helvetica", "", 10)
        pdf.set_text_color(*DARK)
        for name, n in per_dish.items():
            pdf.cell(8)
            pdf.cell(0, 6, t(f"{n} x {name}"), new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    if pending:
        pdf.ln(4)
        pdf.set_font("Helvetica", "B", 11)
        pdf.set_text_color(*GREY)
        pdf.cell(0, 7, t(f"Reservas sem confirmação de presença: {len(pending)}"),
                 new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        pdf.set_font("Helvetica", "", 9)
        names = ", ".join(f"{o['user_name']} ({dish_label(o['category'], o.get('kind', ''))})" for o in pending)
        pdf.multi_cell(0, 5, t(names))
    return bytes(pdf.output())


def meals_list_pdf(data: dict) -> bytes:
    """Lista de refeições de um período (Administração)."""
    pdf = BrandedPDF("Lista de refeições")
    pdf.alias_nb_pages()
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 20)
    pdf.cell(0, 10, t("Lista de refeições"), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_font("Helvetica", "", 11)
    pdf.set_text_color(*GREY)
    pdf.multi_cell(0, 6, t(data["label"]), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.ln(3)

    tot = data["totals"]
    _total_boxes(pdf, tot, tot["total"])
    pdf.set_text_color(*GREY)
    pdf.set_font("Helvetica", "", 9)
    pdf.cell(0, 5, t(f"Presenças confirmadas: {tot['confirmed']} de {tot['total']}"), new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    def header_row(cols):
        pdf.set_fill_color(*DARK)
        pdf.set_text_color(255, 255, 255)
        pdf.set_font("Helvetica", "B", 9.5)
        for label, w in cols:
            pdf.cell(w, 7, t(label), fill=True, new_x=XPos.RIGHT)
        pdf.ln(7)
        pdf.set_font("Helvetica", "", 9.5)
        pdf.set_text_color(*DARK)

    # Resumo por dia
    pdf.ln(3)
    pdf.set_font("Helvetica", "B", 12)
    pdf.set_text_color(*DARK)
    pdf.cell(0, 8, t("Resumo por dia"), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    day_cats = db.count_columns(data["per_day"])
    cw = round(110 / (len(day_cats) + 1), 2)
    day_cols = [("Data", 40)] + [(db.COLUMN_LABELS[c], cw) for c in day_cats] + [("Total", cw), ("Confirmadas", 30)]
    header_row(day_cols)
    if not data["per_day"]:
        pdf.cell(180, 8, t("Sem refeições no período."), border="B", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    for i, d in enumerate(data["per_day"]):
        if pdf.get_y() > 272:
            pdf.add_page()
            header_row(day_cols)
        fill = i % 2 == 1
        pdf.set_fill_color(*LIGHT)
        day = date.fromisoformat(d["meal_date"])
        pdf.cell(40, 7, t(f"{timeutil.short_date(day)} ({timeutil.WEEKDAYS[day.weekday()][:3]})"), fill=fill, new_x=XPos.RIGHT)
        for key in (*day_cats, "total", "confirmed"):
            pdf.cell(cw if key != "confirmed" else 30, 7, str(d.get(key, 0)), fill=fill, new_x=XPos.RIGHT)
        pdf.ln(7)

    # Totais por prato
    pdf.ln(4)
    pdf.set_font("Helvetica", "B", 12)
    pdf.cell(0, 8, t("Totais por prato"), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_font("Helvetica", "", 9.5)
    for d in data["per_dish"]:
        pdf.set_text_color(*CAT_COLORS.get(d["category"], DARK))
        pdf.set_font("Helvetica", "B", 9.5)
        pdf.cell(22, 6, t(dish_label(d["category"], d.get("kind", ""))), new_x=XPos.RIGHT)
        pdf.set_text_color(*DARK)
        pdf.set_font("Helvetica", "", 9.5)
        pdf.cell(0, 6, t(f"{d['count']} x {d['dish_name']}"), new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    # Por empresa
    if data.get("per_company"):
        pdf.ln(4)
        pdf.set_font("Helvetica", "B", 12)
        pdf.set_text_color(*DARK)
        pdf.cell(0, 8, t("Por empresa"), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        comp_cats = db.count_columns(data["per_company"])
        ccw = round(125 / (len(comp_cats) + 1), 2)
        comp_cols = [("Empresa", 55)] + [(db.COLUMN_LABELS[c], ccw) for c in comp_cats] + [("Total", ccw)]
        header_row(comp_cols)
        for i, c in enumerate(data["per_company"]):
            fill = i % 2 == 1
            pdf.set_fill_color(*LIGHT)
            pdf.cell(55, 7, _clip(pdf, c["company"], 53), fill=fill, new_x=XPos.RIGHT)
            for k in (*comp_cats, "total"):
                pdf.cell(ccw, 7, str(c.get(k, 0)), fill=fill, new_x=XPos.RIGHT)
            pdf.ln(7)

    # Detalhe
    pdf.ln(4)
    pdf.set_font("Helvetica", "B", 12)
    pdf.cell(0, 8, t("Detalhe"), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    cols = [("Data", 16), ("Nome", 48), ("Empresa", 26), ("Categoria", 22), ("Prato", 50), ("Presença", 18)]
    header_row(cols)
    for i, r in enumerate(data["rows"]):
        if pdf.get_y() > 272:
            pdf.add_page()
            header_row(cols)
        fill = i % 2 == 1
        pdf.set_fill_color(*LIGHT)
        pdf.set_text_color(*DARK)
        pdf.cell(16, 7, timeutil.short_date(date.fromisoformat(r["meal_date"]))[:5], fill=fill, new_x=XPos.RIGHT)
        pdf.cell(48, 7, _clip(pdf, r["user_name"], 46), fill=fill, new_x=XPos.RIGHT)
        pdf.cell(26, 7, _clip(pdf, r.get("company") or "-", 24), fill=fill, new_x=XPos.RIGHT)
        pdf.set_text_color(*CAT_COLORS.get(r["category"], DARK))
        pdf.cell(22, 7, t(dish_label(r["category"], r.get("kind", ""))), fill=fill, new_x=XPos.RIGHT)
        pdf.set_text_color(*DARK)
        pdf.cell(50, 7, _clip(pdf, r["dish_name"], 48), fill=fill, new_x=XPos.RIGHT)
        pdf.cell(18, 7, timeutil.fmt_time(r["confirmed_at"]) or "-", fill=fill, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    return bytes(pdf.output())


def orders_list_pdf(data: dict, mono: bool = False) -> bytes:
    """Lista de pedidos para a cozinha organizar a produção: por prato, por empresa e nominal.
    mono=True: versão em preto e branco (tons de cinzento), para a impressão automática sem cor."""
    pdf = BrandedPDF("Lista de pedidos para a cozinha", mono=mono)
    pdf.alias_nb_pages()
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 20)
    pdf.cell(0, 10, t("Lista de pedidos"), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_font("Helvetica", "", 12)
    pdf.set_text_color(*GREY)
    pdf.cell(0, 7, t(data["long_date"].capitalize()), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_font("Helvetica", "", 9)
    estado = "Pedidos fechados" if data["closed"] else "Pedidos ainda abertos"
    pdf.cell(0, 5, t(f"{estado} - prazo: {data['deadline_text']}"), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.ln(3)

    tot = data["totals"]
    _total_boxes(pdf, tot, tot["total"])

    def section(title):
        pdf.ln(2)
        pdf.set_font("Helvetica", "B", 12)
        pdf.set_text_color(*DARK)
        pdf.cell(0, 8, t(title), new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    def header_row(cols):
        pdf.set_fill_color(*DARK)
        pdf.set_text_color(255, 255, 255)
        pdf.set_font("Helvetica", "B", 9.5)
        for label, w in cols:
            pdf.cell(w, 7, t(label), fill=True, new_x=XPos.RIGHT)
        pdf.ln(7)
        pdf.set_font("Helvetica", "", 10)
        pdf.set_text_color(*DARK)

    # 1. Produção por prato
    section("1. Quantidades por prato")
    cols = [("Categoria", 30), ("Prato", 126), ("Qtd.", 24)]
    header_row(cols)
    if not data["dishes"]:
        pdf.cell(180, 8, t("Sem pedidos para este dia."), border="B", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    for i, d in enumerate(data["dishes"]):
        fill = i % 2 == 1
        pdf.set_fill_color(*LIGHT)
        pdf.set_text_color(*CAT_COLORS.get(d["category"], DARK))
        pdf.set_font("Helvetica", "B", 10)
        pdf.cell(30, 8, t(dish_label(d["category"], d.get("kind", ""))), fill=fill, new_x=XPos.RIGHT)
        pdf.set_text_color(*DARK)
        pdf.set_font("Helvetica", "", 10)
        pdf.cell(126, 8, _clip(pdf, d["dish_name"], 124), fill=fill, new_x=XPos.RIGHT)
        pdf.set_font("Helvetica", "B", 11)
        pdf.cell(24, 8, str(d["count"]), fill=fill, align="C", new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    # 2. Por empresa
    section("2. Por empresa")
    comp_cats = db.count_columns(data["companies"])
    ccw = round(125 / (len(comp_cats) + 1), 2)
    cols = [("Empresa", 55)] + [(db.COLUMN_LABELS[c], ccw) for c in comp_cats] + [("Total", ccw)]
    header_row(cols)
    for i, c in enumerate(data["companies"]):
        fill = i % 2 == 1
        pdf.set_fill_color(*LIGHT)
        pdf.cell(55, 7, _clip(pdf, c["company"], 53), fill=fill, new_x=XPos.RIGHT)
        for k in comp_cats:
            pdf.cell(ccw, 7, str(c.get(k, 0)), fill=fill, new_x=XPos.RIGHT)
        pdf.set_font("Helvetica", "B", 10)
        pdf.cell(ccw, 7, str(c["total"]), fill=fill, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        pdf.set_font("Helvetica", "", 10)
    if not data["companies"]:
        pdf.cell(180, 7, "-", border="B", new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    # 3. Lista nominal, agrupada por prato (para preparar e entregar)
    section("3. Lista nominal por prato")
    for d in data["dishes"]:
        if pdf.get_y() > 262:
            pdf.add_page()
        pdf.set_fill_color(*CAT_COLORS.get(d["category"], DARK))
        pdf.set_text_color(255, 255, 255)
        pdf.set_font("Helvetica", "B", 10)
        pdf.cell(0, 7, _clip(pdf, f"  {dish_label(d['category'], d.get('kind', '')).upper()} - {d['dish_name']}  ({d['count']})", 176),
                 fill=True, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        pdf.set_text_color(*DARK)
        pdf.set_font("Helvetica", "", 9.5)
        people = sorted(d["people"], key=lambda p: (p["company"], p["name"]))
        for j in range(0, len(people), 2):
            if pdf.get_y() > 278:
                pdf.add_page()
            for p in people[j:j + 2]:
                pdf.cell(6, 6, "-", new_x=XPos.RIGHT)
                pdf.cell(84, 6, _clip(pdf, f"{p['name']} ({p['company']})", 82), new_x=XPos.RIGHT)
            pdf.ln(6)
        pdf.ln(1)

    # 4. Jantares de convidados (sem escolha de prato)
    dinners = data.get("dinners") or []
    if dinners:
        if pdf.get_y() > 240:
            pdf.add_page()
        section(f"4. Jantares de convidados ({len(dinners)})")
        pdf.set_font("Helvetica", "I", 9)
        pdf.set_text_color(*GREY)
        pdf.multi_cell(0, 5, t(f"Sem escolha: com o que houver disponível na cozinha. Ainda se podem marcar até às "
                               f"{data.get('dinner_label', '14h30')} do próprio dia."), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        pdf.set_text_color(*DARK)
        pdf.set_font("Helvetica", "", 9.5)
        pdf.ln(1)
        for x in dinners:
            if pdf.get_y() > 278:
                pdf.add_page()
            pdf.cell(6, 6, "-", new_x=XPos.RIGHT)
            pdf.cell(0, 6, _clip(pdf, f"{x['guest_name']} ({x['company'] or '-'}) - convidado de {x['host_name']}", 170),
                     new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    return bytes(pdf.output())


def printer_test_pdf() -> bytes:
    """Página de teste A4 em PDF: margens, régua de 10 cm, cores, cinzentos, letras e acentos."""
    pdf = BrandedPDF("Teste de impressora A4")
    pdf.alias_nb_pages()
    pdf.set_auto_page_break(False)
    pdf.add_page()
    # cantos a 5 mm da borda da folha
    pdf.set_draw_color(0, 0, 0)
    pdf.set_line_width(0.5)
    for x, y, dx, dy in ((5, 5, 1, 1), (205, 5, -1, 1), (5, 292, 1, -1), (205, 292, -1, -1)):
        pdf.set_draw_color(*(ACCENT if y < 26 else (0, 0, 0)))  # os de cima ficam sobre a faixa escura
        pdf.line(x, y, x + 12 * dx, y)
        pdf.line(x, y, x, y + 12 * dy)
    pdf.set_draw_color(0, 0, 0)
    pdf.set_font("Helvetica", "B", 20)
    pdf.cell(0, 10, t("Página de teste A4"), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_font("Helvetica", "", 10)
    pdf.set_text_color(*GREY)
    pdf.cell(0, 6, t(f"Impresso em {timeutil.now().strftime('%d/%m/%Y %H:%M:%S')}"), new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    def title(text):
        pdf.ln(3)
        pdf.set_font("Helvetica", "B", 12)
        pdf.set_text_color(*DARK)
        pdf.cell(0, 8, t(text), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        pdf.set_font("Helvetica", "", 10)

    title("1. Margens e régua (deve medir 10 cm)")
    pdf.cell(0, 5, t("Os quatro cantos em L devem aparecer completos."), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    y = pdf.get_y() + 2
    pdf.set_line_width(0.3)
    pdf.rect(15, y, 100, 9)
    for i in range(0, 101):
        h = 4 if i % 10 == 0 else (2.5 if i % 5 == 0 else 1.5)
        pdf.line(15 + i, y, 15 + i, y + h)
        if i % 10 == 0:
            pdf.set_font("Helvetica", "", 7)
            pdf.text(15 + i + 0.5, y + 8, str(i // 10))
    pdf.set_y(y + 13)

    title("2. Cores")
    colors = [("Ciano", (0, 163, 224)), ("Magenta", (230, 0, 126)), ("Amarelo", (255, 237, 0)), ("Preto", (0, 0, 0)),
              ("Carne", CAT_COLORS["carne"]), ("Peixe", CAT_COLORS["peixe"]), ("Vegan", CAT_COLORS["vegan"]), ("Dieta", CAT_COLORS["dieta"])]
    y = pdf.get_y()
    for i, (name, rgb) in enumerate(colors):
        x = 15 + (i % 4) * 45
        yy = y + (i // 4) * 16
        pdf.set_fill_color(*rgb)
        pdf.rect(x, yy, 43, 14, style="F")
        pdf.set_text_color(255, 255, 255) if name not in ("Amarelo", "Marca") else pdf.set_text_color(0, 0, 0)
        pdf.set_font("Helvetica", "B", 9)
        pdf.text(x + 2, yy + 12, t(name))
    pdf.set_y(y + 34)

    title("3. Tons de cinzento")
    y = pdf.get_y()
    for i in range(9):
        v = min(255, i * 32)
        pdf.set_fill_color(v, v, v)
        pdf.rect(15 + i * 20, y, 20, 12, style="DF")
    pdf.set_y(y + 15)

    title("4. Tamanhos de letra")
    pdf.set_text_color(*DARK)
    for size in (8, 10, 12, 16, 24):
        pdf.set_font("Helvetica", "", size)
        pdf.cell(0, size * 0.5 + 2, t(f"{size} pt - Almoço de bacalhau à Brás"), new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    title("5. Caracteres portugueses")
    pdf.set_font("Helvetica", "", 14)
    pdf.cell(0, 8, t("ã õ ç á é í ó ú à â ê ô  Ã Õ Ç Á É Í Ó Ú  º ª"), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_font("Helvetica", "", 9)
    pdf.set_text_color(*GREY)
    pdf.ln(4)
    pdf.multi_cell(0, 5, t("Se tudo estiver legível e alinhado, a impressora está pronta para os relatórios do refeitório. "
                           "Imprima a 100% (sem 'ajustar à página') para que a régua meça exatamente 10 cm."))
    return bytes(pdf.output())


def _clip(pdf: FPDF, text: str, width: float) -> str:
    text = t(text)
    if pdf.get_string_width(text) <= width:
        return text
    while text and pdf.get_string_width(text + "...") > width:
        text = text[:-1]
    return text + "..."
