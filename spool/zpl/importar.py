"""ZPL colado -> layout editável (versão 3).

Segurança: o ZPL colado nunca vai para a impressora. Só os comandos de desenho viram
elementos (texto, caixa, linha, círculo, código de barras, QR, imagem); o motor gera o ZPL
de novo. Configuração da impressora (~JS, ^JU, ^MD, ^PR, ~SD, ^MN, ^MT, ~JR, ^ID, ^DF...)
é ignorada e listada.

{campo} sozinho no ^FD (texto, código de barras ou QR) vira o campo "campo" do layout.
"""
import base64
import re
import zlib

LIMITE = 2_000_000          # caracteres de ZPL aceitos
MAX_ELEMENTOS = 300
MAX_LADO = 2000             # pontos: maior largura/altura de imagem aceita
MAX_BITMAP = MAX_LADO * MAX_LADO // 8   # bytes de bitmap aceitos (~DG e ^GF)
# comandos de desenho e posição entendidos
DESENHO = {"FO", "FT", "FD", "FS", "FH", "FB", "FR", "A0", "CF", "GB", "GC", "GE", "BY", "BC", "BE", "B3", "B2", "BQ",
           "GF", "XG", "LH", "PW", "LL", "XA", "XZ", "CI", "FX", "PQ"}
# configuração da impressora: ignorada e avisada
CONFIG = {"JS", "TA", "JU", "MD", "PR", "SD", "MN", "MT", "JR", "JC", "JD", "LT", "LS", "MM", "PO", "PM", "JM", "LR",
          "ID", "DF", "XF", "DY", "EG", "HZ", "HH", "JZ", "SC", "KN", "NI", "NC", "CC", "CT", "CD", "JB", "JH", "JI",
          "KP", "SN", "SF", "SO", "SQ", "SR", "WD", "HT", "ML", "MP", "MU", "PF", "PP", "PH", "PS", "SE", "SL", "ST",
          "SX", "SZ"}
TOPO_TEXTO = 0.78           # ^FT = linha de base; topo ~ altura da fonte x 0,78
LINHA_PROPORCAO = 4         # ^GB cheio com comprimento >= 4x a espessura vira "linha"

# simbologia: (id, posição da altura, posição da legenda) nos parâmetros do comando
BARRAS = {"BC": ("code128", 1, 2), "BE": ("ean13", 1, 2), "B3": ("code39", 2, 3), "B2": ("itf", 1, 2)}

# compressão ASCII do ZPL: G..Y = 1..19 repetições, g..z = 20..400
_REPETE = {**{chr(ord("G") + i): i + 1 for i in range(19)}, **{chr(ord("g") + i): (i + 1) * 20 for i in range(20)}}
_CAMPO = r"\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}"


def bitmap_grande(linha: int, total: int) -> bool:
    """Tamanho declarado fora do limite (evita alocar o que o ZPL pedir)."""
    return total > MAX_BITMAP or linha * 8 > MAX_LADO or total // max(1, linha) > MAX_LADO


def _hex_bitmap(dados: str, linha: int, total: int) -> str:
    """Dados do ~DG/^GF (hex, compressão ASCII, :Z64: ou :B64:) -> hex do bitmap (1 = preto)."""
    if bitmap_grande(linha, total):
        raise ValueError("imagem grande demais")
    dados = re.sub(r"\s", "", dados)
    if dados.startswith((":Z64:", ":B64:")):
        b = base64.b64decode(dados[5:].split(":")[0])
        if dados.startswith(":Z64:"):
            b = zlib.decompressobj().decompress(b, total)     # nunca mais que o bitmap declarado
        return b.hex().upper()[:total * 2]
    lin_hex, linhas, atual, n = linha * 2, [], "", 0
    for c in dados:
        if len(linhas) * lin_hex >= total * 2:
            break
        if c in _REPETE:
            n = min(n + _REPETE[c], total * 2)
        elif c in "0123456789ABCDEFabcdef":
            atual += c.upper() * (n or 1)
            n = 0
        elif c == ",":                       # resto da linha em 0
            atual = atual.ljust(lin_hex, "0")
        elif c == "!":                       # resto da linha em 1
            atual = atual.ljust(lin_hex, "F")
        elif c == ":":                       # repete a linha anterior
            linhas.append(linhas[-1] if linhas else "0" * lin_hex)
        while len(atual) >= lin_hex:
            linhas.append(atual[:lin_hex])
            atual = atual[lin_hex:]
    if atual:
        linhas.append(atual.ljust(lin_hex, "0"))
    return "".join(linhas)[:total * 2].ljust(total * 2, "0")


def _tokens(texto: str):
    """(prefixo, comando, parâmetros). ^FD e ^FX vão até o ^FS."""
    i, n = 0, len(texto)
    maiusc = texto.upper()
    while i < n:
        if texto[i] not in "^~":
            i += 1
            continue
        pre, cmd = texto[i], maiusc[i + 1:i + 3]
        i += 3
        if cmd in ("FD", "FX"):
            j = maiusc.find("^FS", i)
            j = n if j < 0 else j
        else:
            m = re.search(r"[\^~]", texto[i:])
            j = i + m.start() if m else n
        yield pre, cmd, texto[i:j]
        i = j


def _etiquetas(texto: str) -> tuple:
    """Divide em etiquetas (^XA...^XZ) e junta os gráficos ~DG de qualquer lugar do arquivo."""
    graficos, blocos, atual, ignorados = {}, [], None, []
    for pre, cmd, par in _tokens(texto):
        if pre == "~" and cmd == "DG":
            p = par.split(",", 3)
            if len(p) == 4:
                total, linha = _n(p[1]), _n(p[2], 1) or 1
                nome = p[0].strip().upper()
                # grande demais: guarda None e o ^XG avisa
                graficos[nome] = None if bitmap_grande(linha, total) else (linha, total, _hex_bitmap(p[3], linha, total))
            continue
        if cmd == "XA":
            atual = []
        elif cmd == "XZ":
            if atual:
                blocos.append(atual)
            atual = None
        elif atual is None or cmd in CONFIG:
            if atual is not None or cmd not in DESENHO:
                ignorados.append(pre + cmd)
        else:
            atual.append((pre, cmd, par))
    return blocos, graficos, ignorados


def _fh(valor: str, ind: str) -> str:
    """Decodifica ^FH (_XX em hex)."""
    def troca(m):
        return bytes.fromhex(m.group(1)).decode("latin-1")
    return re.sub(re.escape(ind) + r"([0-9A-Fa-f]{2})", troca, valor)


def _n(v, padrao=0):
    try:
        return int(float(str(v).strip()))
    except (TypeError, ValueError):
        return padrao


def _p(p: list, i: int, padrao=""):
    return p[i] if len(p) > i else padrao


def _converter(bloco: list, graficos: dict, avisos: list, ignorados: list) -> tuple:
    """Uma etiqueta -> (elementos, largura, altura)."""
    els, pw, ll, lh = [], 0, 0, (0, 0)
    st = {}                    # estado do campo atual (até o ^FS)
    fonte_padrao = (30, 30)
    by = (2, 3, 60)

    def novo(el):
        el["id"] = f"e{len(els) + 1}"
        els.append(el)

    for pre, cmd, par in bloco:
        p = par.split(",")
        if cmd == "PW":
            pw = _n(p[0])
        elif cmd == "LL":
            ll = _n(p[0])
        elif cmd == "LH":
            lh = (_n(p[0]), _n(_p(p, 1, 0)))
        elif cmd == "CF":
            h = _n(_p(p, 1, 30), 30)
            fonte_padrao = (h, _n(_p(p, 2, 0)) or h)
        elif cmd in ("FO", "FT"):
            st["pos"] = (cmd, _n(p[0]) + lh[0], _n(_p(p, 1, 0)) + lh[1])
        elif cmd == "A0" or (cmd[:1] == "A" and cmd not in DESENHO):
            if cmd != "A0":
                avisos.append(f"Fonte ^{cmd} trocada pela fonte 0.")
            if (p[0] or "N").upper()[:1] != "N":
                avisos.append("Texto girado não é suportado: ficou na horizontal.")
            h = _n(_p(p, 1, 0)) or fonte_padrao[0]
            st["fonte"] = (h, _n(_p(p, 2, 0)) or h)
        elif cmd == "FH":
            st["fh"] = par[:1] or "_"
        elif cmd == "FB":
            st["fb"] = (_n(p[0]), _p(p, 3, "L").upper()[:1] or "L")
        elif cmd == "FR":
            st["fr"] = True
        elif cmd == "BY":
            by = (_n(p[0], 2) or 2, _n(_p(p, 1, 3), 3), _n(_p(p, 2, by[2]), by[2]) or by[2])
        elif cmd in BARRAS:
            simb, ih, il = BARRAS[cmd]
            h = _n(_p(p, ih, 0)) or by[2]
            legenda = _p(p, il, "Y").upper()[:1] != "N"
            st["barcode"] = (simb, h, legenda)
        elif cmd == "BQ":
            st["qr"] = _n(_p(p, 2, 4), 4) or 4
        elif cmd in ("GB", "GC", "GE"):
            if "pos" not in st:
                continue
            modo, x, y = st["pos"]
            if cmd == "GB":
                w, h, t = _n(p[0], 1) or 1, _n(_p(p, 1, 1), 1) or 1, _n(_p(p, 2, 1), 1) or 1
                w, h = max(w, t), max(h, t)
                if modo == "FT":
                    y -= h
                if min(w, h) == t and max(w, h) >= LINHA_PROPORCAO * t:
                    novo({"tipo": "linha", "nome": "Linha", "x": x, "y": y, "w": max(w, h), "esp": t,
                          "orient": "H" if w >= h else "V"})
                else:
                    novo({"tipo": "caixa", "nome": "Caixa", "x": x, "y": y, "w": w, "h": h, "esp": t,
                          "preenchido": t >= min(w, h)})
            else:
                d, t = _n(p[0], 10) or 10, _n(_p(p, 1, 1), 1) or 1
                if cmd == "GE":
                    avisos.append("Elipse virou círculo.")
                novo({"tipo": "circulo", "nome": "Círculo", "x": x, "y": y - (d if modo == "FT" else 0),
                      "d": d, "esp": t, "preenchido": t * 2 >= d})
            st.clear()
        elif cmd in ("XG", "GF"):
            if "pos" not in st:
                continue
            modo, x, y = st["pos"]
            if cmd == "XG":
                nome = p[0].strip().upper()
                chave = nome if nome in graficos else nome.split(":")[-1]
                g = graficos.get(chave)
                if chave in graficos and g is None:
                    avisos.append(f"Imagem {nome} grande demais (máximo {MAX_LADO}×{MAX_LADO} pontos): ignorada.")
                    st.clear()
                    continue
                if not g:
                    avisos.append(f"Imagem {nome} não está no arquivo (gravada só na impressora): ignorada.")
                    st.clear()
                    continue
                linha, total, hexd = g
            else:
                if (p[0] or "A").upper()[:1] not in ("A", "B", "C"):
                    st.clear()
                    continue
                total, linha = _n(_p(p, 2, 0)), _n(_p(p, 3, 1), 1) or 1
                if bitmap_grande(linha, total):
                    avisos.append(f"Imagem ^GF grande demais (máximo {MAX_LADO}×{MAX_LADO} pontos): ignorada.")
                    st.clear()
                    continue
                hexd = _hex_bitmap(",".join(p[4:]), linha, total)
            hw, hh = linha * 8, max(1, total // max(1, linha))
            novo({"tipo": "imagem", "nome": "Imagem", "x": x, "y": y - (hh if modo == "FT" else 0),
                  "w": hw, "h": hh, "hw": hw, "hh": hh, "hex": hexd, "src": "", "limiar": 50,
                  "dither": False, "inv": False})
            st.clear()
        elif cmd == "FD":
            if "pos" not in st:
                st.clear()
                continue
            modo, x, y = st["pos"]
            valor = _fh(par, st["fh"]) if "fh" in st else par
            if "barcode" in st:
                simb, h, legenda = st["barcode"]
                if simb == "code128":
                    valor = re.sub(r"^>[0-9:;<=]", "", valor)     # tira o código de início
                novo({"tipo": "barcode", "nome": "Código de barras", "x": x, "y": y - (h if modo == "FT" else 0),
                      "campo": "", "texto": valor[:120], "simb": simb, "h": h, "modulo": by[0], "legenda": legenda})
            elif "qr" in st:
                novo({"tipo": "qrcode", "nome": "QR Code", "x": x, "y": y, "campo": "",
                      "texto": re.sub(r"^[LMQH][AM],", "", valor)[:120], "mag": st["qr"],
                      "nivel": valor[:1] if valor[:1] in ("L", "M", "Q", "H") else "M"})
            else:
                h, w = st.get("fonte", fonte_padrao)
                fb, al = st.get("fb", (0, "L"))
                novo({"tipo": "texto", "nome": "Texto", "x": x,
                      "y": y - (round(h * TOPO_TEXTO) if modo == "FT" else 0), "fonte": h, "larg": w,
                      "campo": "", "texto": valor[:120], "fb": fb, "align": al, "invertido": bool(st.get("fr"))})
            st.clear()
        elif cmd == "FS":
            st.clear()
        elif cmd not in DESENHO:
            ignorados.append(pre + cmd)
    return els, pw, ll


def _falha(msg: str) -> dict:
    return {"ok": False, "erro": msg, "layout": None, "campos": [], "avisos": [], "ignorados": [], "variaveis": []}


def importar(texto_zpl: str) -> dict:
    """ZPL -> {"ok", "layout", "campos", "avisos", "ignorados", "variaveis"}; falha -> ok False e "erro".

    "variaveis": ids de elementos cujo texto muda entre as etiquetas do arquivo.
    """
    if not isinstance(texto_zpl, str) or not texto_zpl.strip():
        return _falha("Cole o código ZPL.")
    if len(texto_zpl) > LIMITE:
        return _falha("ZPL grande demais.")
    blocos, graficos, ignorados = _etiquetas(texto_zpl)
    blocos = [b for b in blocos if any(c in ("FD", "GB", "GC", "GE", "XG", "GF") for _, c, _ in b)]
    if not blocos:
        return _falha("Nenhuma etiqueta com desenho (^XA ... ^XZ) encontrada.")
    avisos = []
    try:
        convertidos = [_converter(b, graficos, avisos, ignorados) for b in blocos]
    except (ValueError, zlib.error) as e:
        return _falha(f"ZPL com dados inválidos: {e}")
    els, pw, ll = convertidos[0]
    if len(els) > MAX_ELEMENTOS:
        return _falha("Elementos demais na etiqueta.")

    variaveis = []
    if len(convertidos) > 1:
        avisos.append(f"{len(convertidos)} etiquetas no arquivo: usada a 1ª como modelo.")
        for k, el in enumerate(els):
            vals = {(c[0][k].get("texto") if k < len(c[0]) else None) for c in convertidos}
            if el.get("texto") is not None and len(vals) > 1:
                variaveis.append(el["id"])

    campos = []
    for el in els:
        if el["tipo"] not in ("texto", "barcode", "qrcode"):
            continue
        txt = str(el.get("texto") or "").strip()
        m = re.fullmatch(_CAMPO, txt)
        if m:
            cid = m.group(1).lower()
            el["campo"], el["texto"], el["nome"] = cid, "", "Campo: " + cid
            if cid not in campos:
                campos.append(cid)
            if el["id"] in variaveis:
                variaveis.remove(el["id"])
        elif re.search(_CAMPO, txt):
            avisos.append(f"'{txt[:40]}': campo junto com outro texto fica fixo; use um ^FD só com {{campo}}.")
    for el in els:
        if el["id"] in variaveis:
            el["nome"] += " (muda)"

    layout = {"versao": 3, "largura": pw or 800, "altura": ll or 560,
              "global": {"escala": 1.0, "desloc_x": 0, "desloc_y": 0}, "elementos": els}
    return {"ok": True, "layout": layout, "campos": campos, "avisos": list(dict.fromkeys(avisos)),
            "ignorados": sorted(set(ignorados)), "variaveis": variaveis}
