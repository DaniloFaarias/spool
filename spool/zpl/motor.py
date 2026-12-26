"""Motor ZPL do Spool: layout + campos + volume -> texto ZPL.

O módulo entrega o volume (formato em docs/arquitetura.md), os campos de texto da etiqueta
e as opções do motor. O motor desenha texto (com ajuste de fonte), caixa, linha, círculo,
código de barras, QR, imagem e a tabela de grade (cores x tamanhos).

Ao mudar a assinatura de zpl_etiqueta ou dos utilitários, suba MOTOR_API.
Simbologia nova: acrescentar em SIMBOLOGIAS; editor e modelos passam a aceitar.
"""
import unicodedata

MOTOR_API = 2                 # interface do motor
MOTOR_VERSAO = "2026-12-26.1"   # identificação no log

TABELA_GAP = 6       # espaço entre o cabeçalho e a 1ª linha da tabela
LINHAS_BASE = 5      # linhas para as quais a altura da tabela é pensada; com mais, linhas e fontes encolhem
TABELA_FIM = 60      # coluna "XX" (final do produto), só quando alguma cor tem "fim"

OPCOES_PADRAO = {
    "ajuste_fonte": True,    # reduz a fonte de campo longo até caber no ^FB
    "code128_auto": False,   # ^BC com modo A
    "cond_lacre": True,      # respeita cond="lacre" (só imprime se "obs" tiver LACRE)
    "max_cores": 5,          # linhas de cor aceitas na tabela
}

TIPOS = ("texto", "barcode", "qrcode", "caixa", "linha", "circulo", "imagem", "tabela")

# Valores assumidos quando o elemento não traz a chave (layout validado sempre traz).
PADROES = {
    "texto": {"campo": "", "texto": "", "fonte": 20, "larg": 0, "fb": 0, "align": "L", "invertido": False},
    "barcode": {"campo": "", "texto": "", "simb": "code128", "h": 60, "modulo": 2, "legenda": False},
    "qrcode": {"campo": "", "texto": "", "mag": 4, "nivel": "M"},
    "caixa": {"w": 10, "h": 10, "esp": 1, "preenchido": False},
    "linha": {"w": 100, "esp": 2, "orient": "H"},
    "circulo": {"d": 10, "esp": 1, "preenchido": False},
    "imagem": {"w": 0, "h": 0, "hw": 0, "hh": 0, "hex": ""},
    "tabela": {"w": 730, "h_cab": 34, "h_lin": 36, "w_cor": 100, "w_total": 185, "f_tit": 24,
               "f_cab": 0, "f_cor": 30, "f_val": 32, "sep": True},
}


# ---------------------------------------------------------------------------
# utilitários
# ---------------------------------------------------------------------------

def zpl_txt(valor) -> str:
    """Texto seguro para ZPL: tira ^ e ~ (comandos) e espaços das pontas."""
    return str(valor if valor is not None else "").replace("^", " ").replace("~", " ").strip()


# Larguras da Helvetica-Bold (AFM, em milésimos do corpo) para ASCII 32..126.
_LARG_HB = [
    278, 333, 474, 556, 556, 889, 722, 238, 333, 333, 389, 584, 278, 333, 278, 278,   # espaço a /
    556, 556, 556, 556, 556, 556, 556, 556, 556, 556, 333, 333, 584, 584, 584, 611,   # 0 a ?
    975, 722, 722, 722, 722, 667, 611, 778, 722, 278, 556, 722, 611, 833, 722, 778,   # @ a O
    667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 333, 278, 333, 584, 556,   # P a _
    333, 556, 611, 556, 611, 556, 333, 611, 611, 278, 278, 556, 278, 889, 611, 611,   # ` a o
    611, 611, 389, 556, 333, 611, 556, 778, 556, 556, 500, 389, 280, 389, 584,        # p a ~
]


def _larg_char(c: str) -> int:
    o = ord(c)
    if 32 <= o <= 126:
        return _LARG_HB[o - 32]
    base = unicodedata.normalize("NFKD", c)[:1]          # acentuada: largura da letra base
    if base and 32 <= ord(base) <= 126:
        return _LARG_HB[ord(base) - 32]
    return 556


def largura_est(valor: str, larg: float) -> float:
    """Largura estimada (dots) de um texto na fonte 0 com largura `larg`."""
    return sum(_larg_char(c) for c in valor) / 1000 * 0.88 * larg


def _ean13_dv(doze: str) -> str:
    soma = sum(int(d) * (3 if i % 2 else 1) for i, d in enumerate(doze))
    return str((10 - soma % 10) % 10)


def _d_code128(v):
    return "".join(c for c in v if 32 <= ord(c) <= 126)


def _d_code39(v):
    return "".join(c for c in v.upper() if c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 -.$/+%")


def _d_ean13(v):
    """12 dígitos (a impressora calcula o verificador) ou 13 com verificador correto."""
    if not v.isdigit() or len(v) not in (12, 13):
        return ""
    if len(v) == 13 and _ean13_dv(v[:12]) != v[12]:
        return ""
    return v


def _d_itf(v):
    if not v.isdigit():
        return ""
    return v if len(v) % 2 == 0 else "0" + v


# id -> {"nome" (editor), "dados": fn(texto) -> texto limpo ou "" (não imprime),
#        "zpl": fn(altura, legenda "Y"/"N", opcoes) -> comando da simbologia}.
# ^FO, ^BY e ^FD são do motor.
SIMBOLOGIAS = {
    "code128": {"nome": "Code 128", "dados": _d_code128,
                "zpl": lambda h, i, op: f"^BCN,{h},{i},N,N,A" if op.get("code128_auto") else f"^BCN,{h},{i},N,N"},
    "code39": {"nome": "Code 39", "dados": _d_code39, "zpl": lambda h, i, op: f"^B3N,N,{h},{i},N"},
    "ean13": {"nome": "EAN-13", "dados": _d_ean13, "zpl": lambda h, i, op: f"^BEN,{h},{i},N"},
    "itf": {"nome": "ITF (2 de 5)", "dados": _d_itf, "zpl": lambda h, i, op: f"^B2N,{h},{i},N,N"},
}


def simbologias() -> dict:
    """{id: nome} das simbologias aceitas (editor e validação)."""
    return {k: s["nome"] for k, s in SIMBOLOGIAS.items()}


def dados_barcode(simb: str, valor) -> str:
    """Dado limpo para a simbologia, ou "" se não der para imprimir."""
    s = SIMBOLOGIAS.get(simb)
    return s["dados"](zpl_txt(valor)) if s else ""


def redimensionar_bitmap(hexd: str, w: int, h: int, nw: int, nh: int) -> str:
    """Redimensiona (vizinho mais próximo) um bitmap 1 bit em hex (linhas de ceil(w/8) bytes)."""
    rb, nrb = (w + 7) // 8, (nw + 7) // 8
    src = bytes.fromhex(hexd)
    out = bytearray(nrb * nh)
    for y in range(nh):
        sy = min(h - 1, y * h // nh)
        for x in range(nw):
            sx = min(w - 1, x * w // nw)
            if src[sy * rb + sx // 8] & (0x80 >> (sx % 8)):
                out[y * nrb + x // 8] |= 0x80 >> (x % 8)
    return out.hex().upper()


# ---------------------------------------------------------------------------
# tabela de grade (cores x tamanhos)
# ---------------------------------------------------------------------------

def zpl_tabela(volume: dict, tamanhos: list, el: dict, pos, tam, max_cores: int = 5) -> list:
    """Tabela [XX] + COR + tamanhos (divididos igualmente) + TOTAL (encostado à direita).

    Até LINHAS_BASE linhas sai como no layout; com mais (até max_cores), linhas e fontes
    encolhem para ocupar a mesma altura. Cor com "fim" liga a coluna "XX".
    """
    grade = volume.get("grade") or []
    if len(grade) > max_cores:
        raise ValueError(f"Volume {volume.get('vol')} do pedido {volume.get('pedido')} tem "
                         f"{len(grade)} linhas na grade; a etiqueta comporta {max_cores}.")
    n = len(tamanhos)
    if n == 0 or n > 10:
        raise ValueError(f"Quantidade de tamanhos não suportada na etiqueta: {n}.")

    X, Y, W = el["x"], el["y"], el["w"]
    h_cab, h_lin = el["h_cab"], el["h_lin"]
    w_cor, w_tot = el["w_cor"], el["w_total"]
    w_fim = TABELA_FIM if any(c.get("fim") for c in grade) else 0
    x_cor = X + w_fim
    lg = max(1, (W - w_fim - w_cor - w_tot - 5) // n)
    xs = [x_cor + w_cor + i * lg for i in range(n)]
    x_tot = X + W - w_tot
    f_cab = el["f_cab"] or (24 if n >= 8 else 28)
    f_tit, f_val, f_cor = el["f_tit"], el["f_val"], el["f_cor"]
    n_lin = max(LINHAS_BASE, len(grade))
    if n_lin > LINHAS_BASE:
        h_novo = h_lin * LINHAS_BASE // n_lin
        f_val = max(14, f_val * h_novo // h_lin)
        f_cor = max(14, f_cor * h_novo // h_lin)
        h_lin = h_novo
    y_cab = Y + (h_cab - f_tit) // 2 + 2
    y0 = Y + h_cab + TABELA_GAP

    def celula(x, y, f, w, txt, inv=False):
        return [f"^FO{pos(x)},{pos(y)}", f"^A0N,{tam(f)},{tam(f)}",
                f"^FB{tam(w)},1,0,C{'^FR' if inv else ''}^FD{txt}^FS"]

    # cabeçalho: barra cheia com os títulos invertidos
    z = ["^FX TABELA", f"^FO{pos(X)},{pos(Y)}", f"^GB{tam(W)},{tam(h_cab)},{tam(h_cab)}^FS"]
    if w_fim:
        z += celula(X, y_cab, f_tit, w_fim, "XX", True)
    z += celula(x_cor, y_cab, f_tit, w_cor, "COR", True)
    for x, t in zip(xs, tamanhos):
        z += celula(x, y_cab, f_cab, lg, zpl_txt(t), True)
    z += celula(x_tot, y_cab, f_tit, w_tot, "TOTAL", True)
    if w_fim:
        z += [f"^FO{pos(x_cor)},{pos(y0 - TABELA_GAP)}",
              f"^GB{tam(2)},{tam(h_lin * n_lin + TABELA_GAP)},{tam(2)}^FS"]

    for i in range(n_lin):
        y = y0 + h_lin * i
        yt = y + (h_lin - f_val) // 2
        if i < len(grade):
            c = grade[i]
            tams = c.get("tams") or {}
            if w_fim and c.get("fim"):
                z += celula(X, yt, f_cor, w_fim, zpl_txt(c["fim"]))
            z += celula(x_cor, yt, f_cor, w_cor, zpl_txt(c.get("cor")))
            for x, t in zip(xs, tamanhos):
                v = int(tams.get(t, 0) or 0)
                if v > 0:
                    z += celula(x, yt, f_val, lg, v)
            tt = c["tt"] if "tt" in c else sum(int(q or 0) for q in tams.values())
            z += celula(x_tot, yt, f_val, w_tot, tt)
        if el["sep"]:
            z += [f"^FO{pos(X)},{pos(y + h_lin - 3)}", f"^GB{tam(W)},{tam(1)},{tam(2)}^FS"]
    return z


# ---------------------------------------------------------------------------
# etiqueta
# ---------------------------------------------------------------------------

def _elemento(i: int, bruto) -> dict:
    """Elemento com os valores padrão do tipo; erro de layout -> ValueError."""
    if not isinstance(bruto, dict) or bruto.get("tipo") not in TIPOS:
        raise ValueError(f"Elemento {i + 1} inválido: tipo desconhecido.")
    el = {**PADROES[bruto["tipo"]], **bruto}
    try:
        el["x"], el["y"] = float(el["x"]), float(el["y"])
    except (KeyError, TypeError, ValueError):
        raise ValueError(f"Elemento {i + 1} ({el['tipo']}) sem posição x, y válida.") from None
    if el["tipo"] == "barcode" and el["simb"] not in SIMBOLOGIAS:
        raise ValueError(f"Elemento {i + 1}: simbologia '{el['simb']}' não existe.")
    return el


def zpl_etiqueta(layout: dict, campos: dict, volume: dict | None = None, tamanhos: list | None = None,
                 opcoes: dict | None = None) -> str:
    """ZPL de UMA etiqueta (sempre ^XA ... ^XZ).

    layout   -> layout versão 3
    campos   -> {campo: valor} dos textos, códigos e QR
    volume   -> volume no formato padrão (None = não imprime tabela)
    tamanhos -> colunas de tamanho (ordem da tabela)
    opcoes   -> ver OPCOES_PADRAO
    """
    if not isinstance(layout, dict) or not isinstance(layout.get("elementos"), list):
        raise ValueError("Layout inválido.")
    op = {**OPCOES_PADRAO, **(opcoes or {})}
    campos = campos or {}
    try:
        W, H = int(layout.get("largura", 800)), int(layout.get("altura", 560))
        g = layout.get("global") or {}
        e = float(g.get("escala", 1.0))
        dx, dy = int(g.get("desloc_x", 0)), int(g.get("desloc_y", 0))
    except (TypeError, ValueError):
        raise ValueError("Layout inválido: tamanho ou ajuste global.") from None
    if e <= 0:
        raise ValueError("Layout inválido: escala deve ser maior que zero.")

    def pos(v):
        return round(v * e)

    def tam(v):
        return max(1, round(v * e))

    lacre = "LACRE" in zpl_txt(campos.get("obs")).upper()
    lh_x = round(W / 2 * (1 - e)) + dx      # escala centralizada na etiqueta
    lh_y = round(H / 2 * (1 - e)) + dy

    def valor_de(el):
        return zpl_txt(campos.get(el["campo"]) if el["campo"] else el["texto"])

    out = ["^XA", "^CI28", f"^PW{W}", f"^LL{H}", f"^LH{lh_x},{lh_y}", ""]
    for i, bruto in enumerate(layout["elementos"]):
        el = _elemento(i, bruto)
        if op["cond_lacre"] and el.get("cond") == "lacre" and not lacre:
            continue
        x, y = pos(el["x"]), pos(el["y"])
        tipo = el["tipo"]

        if tipo == "caixa":
            w, h = tam(el["w"]), tam(el["h"])
            esp = min(w, h) if el["preenchido"] else tam(el["esp"])
            out += [f"^FO{x},{y}", f"^GB{w},{h},{esp}^FS", ""]

        elif tipo == "linha":
            comp, esp = tam(el["w"]), tam(el["esp"])
            w, h = (esp, comp) if str(el["orient"]).upper() == "V" else (comp, esp)
            out += [f"^FO{x},{y}", f"^GB{w},{h},{esp}^FS", ""]

        elif tipo == "circulo":
            dia = tam(el["d"])
            esp = dia if el["preenchido"] else tam(el["esp"])
            out += [f"^FO{x},{y}", f"^GC{dia},{esp},B^FS", ""]

        elif tipo == "texto":
            valor = valor_de(el)
            if not valor:
                continue
            fonte = el["fonte"]
            larg = el["larg"] or fonte
            if op["ajuste_fonte"] and el["campo"] and el["fb"] > 0:
                est = largura_est(valor, larg)
                if est > el["fb"]:
                    k = el["fb"] / est
                    fonte, larg = max(14, int(fonte * k)), max(14, int(larg * k))
            out += [f"^FO{x},{y}", f"^A0N,{tam(fonte)},{tam(larg)}"]
            if el["fb"] > 0:
                out.append(f"^FB{tam(el['fb'])},1,0,{el['align']},0")
            if el["invertido"]:
                out.append("^FR")
            out += [f"^FD{valor}^FS", ""]

        elif tipo == "barcode":
            valor = dados_barcode(el["simb"], campos.get(el["campo"]) if el["campo"] else el["texto"])
            if not valor:
                continue
            h = tam(el["h"])
            modulo = max(1, min(10, tam(el["modulo"])))
            cmd = SIMBOLOGIAS[el["simb"]]["zpl"](h, "Y" if el["legenda"] else "N", op)
            out += [f"^FO{x},{y}", f"^BY{modulo},3,{h}", cmd, f"^FD{valor}^FS", ""]

        elif tipo == "qrcode":
            valor = valor_de(el)
            if not valor:
                continue
            mag = max(1, min(10, tam(el["mag"])))
            out += [f"^FO{x},{y}", f"^BQN,2,{mag}", f"^FD{el['nivel']}A,{valor}^FS", ""]

        elif tipo == "tabela":
            if volume is not None and tamanhos:
                el["x"], el["y"] = round(el["x"]), round(el["y"])
                out += zpl_tabela(volume, tamanhos, el, pos, tam, op["max_cores"])
                out.append("")

        elif tipo == "imagem":
            if not el["hex"]:
                continue
            nw, nh = tam(el["w"]), tam(el["h"])
            hexd = el["hex"]
            if (nw, nh) != (el["hw"], el["hh"]):
                hexd = redimensionar_bitmap(hexd, el["hw"], el["hh"], nw, nh)
            rb = (nw + 7) // 8
            total = rb * nh
            out += [f"^FO{x},{y}", f"^GFA,{total},{total},{rb},{hexd}^FS", ""]

    out.append("^XZ")
    return "\n".join(out) + "\n"
