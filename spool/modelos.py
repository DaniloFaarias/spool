"""Modelos de etiqueta avulsos (Novo modelo e Etiqueta avulsa).

Cada modelo fica em <pasta>/<id>.json = {"nome", "campos": [{"id", "label"}], "layout", "original",
"criado", "origem"}. Um .json só com o layout também vale: os campos saem dos elementos.
Na interface os modelos aparecem como "@<id>" (grupo Modelos).
O ZPL colado nunca vai para a impressora: vira layout (importar) e o motor gera o ZPL de novo.
"""
import copy
import csv
import json
import re
import time
import unicodedata
from pathlib import Path
from typing import Callable

from spool.zpl import importar
from spool.zpl import motor
from spool.nucleo.layout import validar_layout as _validar_nucleo
from spool.nucleo.historico import gravar_bytes, trava_arquivo

MAX_LINHAS_AVULSA = 2000
MAX_COPIAS = 50
MAX_HIST = 60
MAX_ELEMENTOS = 300
SEM_IMPRESSORA = "Impressora não configurada."

_TABELA_PADRAO = dict(motor.PADROES["tabela"])


# ---------------------------------------------------------------------------
# Logo Spool: quadrado com a letra "S", desenhado aqui mesmo
# ---------------------------------------------------------------------------

_LETRA_S = ["01111", "10000", "10000", "01110", "00001", "00001", "11110"]   # 5 x 7


def _bitmap_logo(lado: int = 56, borda: int = 4, escala: int = 6) -> str:
    """Bitmap 1 bit (hex) do logo: moldura quadrada com um "S" no meio."""
    rb = (lado + 7) // 8
    bits = bytearray(rb * lado)

    def ponto(x, y):
        bits[y * rb + x // 8] |= 0x80 >> (x % 8)

    for y in range(lado):
        for x in range(lado):
            if x < borda or y < borda or x >= lado - borda or y >= lado - borda:
                ponto(x, y)
    x0 = (lado - 5 * escala) // 2
    y0 = (lado - 7 * escala) // 2
    for ly, linha in enumerate(_LETRA_S):
        for lx, b in enumerate(linha):
            if b == "1":
                for dy in range(escala):
                    for dx in range(escala):
                        ponto(x0 + lx * escala + dx, y0 + ly * escala + dy)
    return bits.hex().upper()


LOGO_HW = LOGO_HH = 56
LOGO_HEX = _bitmap_logo(LOGO_HW)


def _logo(x, y, w, h) -> dict:
    """Logo Spool encaixado (sem distorcer) na área x, y, w, h."""
    k = min(w / LOGO_HW, h / LOGO_HH)
    lw, lh = max(8, round(LOGO_HW * k)), max(8, round(LOGO_HH * k))
    return {"tipo": "imagem", "nome": "Logo Spool", "x": x + (w - lw) // 2, "y": y + (h - lh) // 2,
            "w": lw, "h": lh, "hw": LOGO_HW, "hh": LOGO_HH, "hex": LOGO_HEX, "src": "", "limiar": 50,
            "dither": False, "inv": False}


def trocar_logo(layout: dict) -> int:
    """Texto "LOGO" (e a caixa vazia em volta, se houver) vira o Logo Spool. Devolve quantos trocou."""
    els, n = layout["elementos"], 0
    for t in [e for e in els if e["tipo"] == "texto" and str(e.get("texto", "")).strip().upper() == "LOGO"]:
        tw = t["fb"] or round(len("LOGO") * t["larg"] * 0.6)
        cx, cy = t["x"] + tw / 2, t["y"] + t["fonte"] / 2
        caixas = [c for c in els if c["tipo"] == "caixa" and not c["preenchido"]
                  and c["x"] <= cx <= c["x"] + c["w"] and c["y"] <= cy <= c["y"] + c["h"]
                  and c["w"] * c["h"] < 300 * 200]
        if caixas:
            c = min(caixas, key=lambda c: c["w"] * c["h"])
            e = c["esp"]
            area, sai = (c["x"] + e + 2, c["y"] + e + 2, c["w"] - 2 * e - 4, c["h"] - 2 * e - 4), [c]
        else:
            area, sai = (t["x"], t["y"], max(tw, LOGO_HW), max(t["fonte"], LOGO_HH)), []
        img = _logo(*map(int, area))
        img["id"] = t["id"]
        els[els.index(t)] = img
        for c in sai:
            els.remove(c)
        n += 1
    return n


LAYOUT_BRANCO = {
    "versao": 3, "largura": 800, "altura": 560, "global": {"escala": 1.0, "desloc_x": 0, "desloc_y": 0},
    "elementos": [
        {"id": "e1", "tipo": "caixa", "nome": "Moldura", "x": 16, "y": 16, "w": 768, "h": 528, "esp": 3,
         "preenchido": False},
        dict(_logo(35, 26, 145, 55), id="e2"),
    ],
}


# ---------------------------------------------------------------------------
# validação
# ---------------------------------------------------------------------------

def _num(v, padrao=0.0, lo=-5000.0, hi=5000.0) -> float:
    try:
        v = float(v)
    except (TypeError, ValueError):
        v = padrao
    return max(lo, min(hi, v))


def _int(e: dict, chave: str, padrao, lo, hi) -> int:
    return int(_num(e.get(chave, padrao), padrao, lo, hi))


def slug(nome: str) -> str:
    t = unicodedata.normalize("NFKD", str(nome or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "_", t).strip("_")[:40]


def validar_layout(layout, campos_ok: set) -> dict:
    """Layout limpo (versão 3), só com os campos do modelo; erro -> ValueError. Usa o validador do núcleo."""
    limpo = _validar_nucleo(layout, set(campos_ok or ()), tuple(motor.simbologias()))
    limpo["versao"] = 3
    return limpo

def _celula(v) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "SIM" if v else "NÃO"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    if hasattr(v, "strftime"):
        if getattr(v, "hour", 0) or getattr(v, "minute", 0):
            return v.strftime("%d/%m/%Y %H:%M")
        return v.strftime("%d/%m/%Y")
    return re.sub(r"[\t\r\n]+", " ", str(v)).strip()


def ler_planilha(arq) -> dict:
    """1ª planilha (.xlsx/.xlsm/.csv) -> {"texto": linhas separadas por TAB (1ª = cabeçalho), "linhas": n}.

    Linhas vazias são puladas; no máximo MAX_LINHAS_AVULSA + cabeçalho.
    """
    arq = Path(arq)
    ext = arq.suffix.lower()
    if ext in (".xlsx", ".xlsm"):
        try:
            import openpyxl
        except ImportError:
            raise ValueError("Para ler .xlsx instale o openpyxl (pip install openpyxl) ou salve a planilha em .csv.") from None
        wb = openpyxl.load_workbook(arq, read_only=True, data_only=True)
        try:
            linhas = [[_celula(v) for v in r] for r in wb.worksheets[0].iter_rows(values_only=True)]
        finally:
            wb.close()
    elif ext == ".csv":
        bruto = arq.read_bytes()
        try:
            txt = bruto.decode("utf-8-sig")
        except UnicodeDecodeError:
            txt = bruto.decode("latin-1")
        try:
            dialeto = csv.Sniffer().sniff(txt[:5000], delimiters=";,\t")
        except csv.Error:                          # uma coluna só: padrão do Excel em português
            dialeto = type("_PontoVirgula", (csv.excel,), {"delimiter": ";"})
        linhas = [[_celula(v) for v in r] for r in csv.reader(txt.splitlines(), dialeto)]
    else:
        raise ValueError("Use um arquivo .xlsx, .xlsm ou .csv.")
    linhas = [l for l in linhas if any(l)]
    if not linhas:
        raise ValueError("A planilha está vazia.")
    larg = max(len(l) for l in linhas)
    while larg and not any(len(l) >= larg and l[larg - 1] for l in linhas):
        larg -= 1                                  # tira colunas vazias do fim
    linhas = [(l + [""] * larg)[:larg] for l in linhas[:MAX_LINHAS_AVULSA + 1]]
    return {"texto": "\n".join("\t".join(l) for l in linhas), "linhas": len(linhas)}


def _campos_limpos(campos) -> list:
    out, vistos = [], set()
    for c in campos or []:
        if isinstance(c, str):
            c = {"id": c, "label": c}
        cid = slug(c.get("id") or c.get("label"))
        if cid and cid not in vistos:
            vistos.add(cid)
            out.append({"id": cid, "label": str(c.get("label") or cid)[:40]})
    return out[:30]


def _amostra(campos: list) -> dict:
    return {c["id"]: c["label"].upper() for c in campos}


# ---------------------------------------------------------------------------
# modelos
# ---------------------------------------------------------------------------

class ModelosHub:
    """Modelos em `pasta`; `enviar(zpl) -> descrição do destino` é a impressora (ou None)."""

    def __init__(self, pasta: Path, enviar: Callable[[str], str] | None = None):
        self.pasta = Path(pasta)
        self._enviar = enviar

    # arquivos
    def _arq(self, mid: str) -> Path:
        mid = slug(str(mid).lstrip("@"))
        if not mid:
            raise ValueError("Modelo inválido.")
        return self.pasta / f"{mid}.json"

    def _ler(self, mid: str) -> dict:
        a = self._arq(mid)
        with trava_arquivo(a):
            if not a.exists():
                raise ValueError("Modelo não encontrado.")
            d = json.loads(a.read_text(encoding="utf-8"))
        if "layout" not in d:                      # arquivo só com o layout
            usados = sorted({e.get("campo") for e in d.get("elementos", []) if e.get("campo")})
            d = {"nome": a.stem.replace("layout_", "").replace("_", " ").title(),
                 "campos": [{"id": c, "label": c} for c in usados], "layout": d, "origem": "arquivo"}
        d["campos"] = _campos_limpos(d.get("campos"))
        d["layout"] = validar_layout(d["layout"], {c["id"] for c in d["campos"]})
        return d

    def _gravar(self, mid: str, d: dict):
        """Temporário único + fsync + os.replace, com a trava do arquivo; o anterior fica em .bak."""
        self.pasta.mkdir(parents=True, exist_ok=True)
        a = self._arq(mid)
        with trava_arquivo(a):
            if a.exists():
                gravar_bytes(a.with_suffix(".bak"), a.read_bytes())
            gravar_bytes(a, json.dumps(d, ensure_ascii=False, indent=1).encode("utf-8"))

    def listar(self) -> list:
        """Entradas para a lista da interface (grupo Modelos)."""
        out = []
        if not self.pasta.exists():
            return out
        for a in sorted(self.pasta.glob("*.json")):
            try:
                d = self._ler(a.stem)
            except (OSError, ValueError):
                continue
            nome = d.get("nome") or a.stem
            out.append({"id": "@" + slug(a.stem), "nome": "@" + slug(a.stem), "label": nome,
                        "icon": "".join(w[0] for w in nome.split()[:2]).upper() or "M",
                        "grupo": "Modelos", "disponivel": True, "modelo": True,
                        "recursos": {"zpl": {"campo_codigo": d["campos"][0]["id"] if d["campos"] else ""},
                                     "avulsa": True}})
        return out

    # editor
    def chamar(self, mid: str, funcao: str, payload: dict | None) -> dict:
        p = payload or {}
        try:
            if funcao == "carregar_layout":
                d = self._ler(mid)
                return {"layout": d["layout"], "amostra": _amostra(d["campos"]), "campos": d["campos"]}
            if funcao == "salvar_layout":
                with trava_arquivo(self._arq(mid)):    # ler-alterar-gravar sob a mesma trava
                    d = self._ler(mid)
                    d["layout"] = validar_layout(p.get("layout"), {c["id"] for c in d["campos"]})
                    self._gravar(mid, d)
                return {"ok": True, "layout": d["layout"]}
            if funcao == "restaurar_layout":       # volta ao layout de quando o modelo foi criado
                with trava_arquivo(self._arq(mid)):
                    d = self._ler(mid)
                    if d.get("original"):
                        d["layout"] = validar_layout(d["original"], {c["id"] for c in d["campos"]})
                        self._gravar(mid, d)
                return {"ok": True, "layout": d["layout"]}
            if funcao == "avulsa_info":
                d = self._ler(mid)
                return {"ok": True, "nome": d["nome"], "campos": d["campos"], "layout": d["layout"],
                        "historico": self._hist(mid)[-10:][::-1]}
            if funcao == "avulsa_imprimir":
                return self.imprimir(mid, p.get("linhas"), p.get("copias", 1))
            if funcao == "avulsa_arquivo":
                arq = p.get("caminho")
                if not arq:
                    return {"ok": False, "erro": "Informe o caminho da planilha."}
                return {"ok": True, "arquivo": Path(arq).name, **ler_planilha(arq)}
            if funcao == "avulsa_teste":
                d = self._ler(mid)
                return self.imprimir(mid, [p.get("linha") or _amostra(d["campos"])], 1, registrar=False)
            if funcao == "excluir_modelo":
                a = self._arq(mid)
                a.replace(a.with_suffix(".excluido"))
                return {"ok": True}
            return {"ok": False, "erro": f"Função '{funcao}' não existe para modelos."}
        except (OSError, ValueError, KeyError, TypeError) as e:
            return {"ok": False, "erro": str(e)}

    def teste(self, mid: str, layout=None) -> dict:
        if not self._enviar:
            return {"ok": False, "erro": SEM_IMPRESSORA}
        try:
            d = self._ler(mid)
            lay = validar_layout(layout, {c["id"] for c in d["campos"]}) if layout else d["layout"]
            destino = self._enviar(motor.zpl_etiqueta(lay, _amostra(d["campos"]), None, [], {}))
        except (OSError, ValueError, KeyError, TypeError) as e:
            return {"ok": False, "erro": str(e)}
        return {"ok": True, "msg": f"Etiqueta de teste enviada para {destino}."}

    # Novo modelo
    def importar_zpl(self, texto: str) -> dict:
        r = importar.importar(texto)
        if not r["ok"]:
            return r
        if trocar_logo(r["layout"]):
            r["avisos"].insert(0, "LOGO trocado pelo Logo Spool.")
        tipos = {}
        for e in r["layout"]["elementos"]:
            tipos[e["tipo"]] = tipos.get(e["tipo"], 0) + 1
        r["resumo"] = tipos
        r["valores"] = {e["id"]: e.get("texto", "") for e in r["layout"]["elementos"] if e["id"] in r["variaveis"]}
        return r

    def criar(self, nome: str, origem: str, base: str = "", zpl: str = "", campos=None, mapa=None) -> dict:
        """origem: "zpl" (ZPL colado), "modelo" (cópia de `base`) ou outra (layout em branco)."""
        nome = str(nome or "").strip()[:60]
        mid = slug(nome)
        if not mid:
            return {"ok": False, "erro": "Informe o nome do modelo."}
        if self._arq(mid).exists():
            return {"ok": False, "erro": "Já existe um modelo com esse nome."}
        campos = _campos_limpos(campos)

        def garantir(cid):
            if cid not in [c["id"] for c in campos]:
                campos.append({"id": cid, "label": cid})

        if origem == "zpl":
            imp = importar.importar(zpl)
            if not imp["ok"]:
                return {"ok": False, "erro": imp["erro"]}
            lay = imp["layout"]
            trocar_logo(lay)
            for e in lay["elementos"]:             # {campo} do ZPL já vem como campo
                if e.get("campo"):
                    e["campo"] = slug(e["campo"])
            for cid in (slug(c) for c in imp["campos"]):
                if cid:
                    garantir(cid)
            for eid, cid in (mapa or {}).items():  # elemento escolhido na tela -> campo
                cid = slug(cid)
                if not cid:
                    continue
                garantir(cid)
                for e in lay["elementos"]:
                    if e["id"] == eid and e["tipo"] in ("texto", "barcode", "qrcode"):
                        e["campo"], e["nome"] = cid, "Campo: " + cid
        elif origem == "modelo":
            if not str(base).startswith("@"):
                return {"ok": False, "erro": "Escolha o modelo base."}
            try:
                b = self._ler(base)
            except ValueError as e:
                return {"ok": False, "erro": str(e)}
            lay, campos = copy.deepcopy(b["layout"]), campos or b["campos"]
        else:
            lay = copy.deepcopy(LAYOUT_BRANCO)
        try:
            lay = validar_layout(lay, {c["id"] for c in campos})
        except ValueError as e:
            return {"ok": False, "erro": str(e)}
        d = {"nome": nome, "campos": campos, "layout": lay, "original": copy.deepcopy(lay),
             "criado": time.strftime("%Y-%m-%d %H:%M:%S"), "origem": origem}
        self._gravar(mid, d)
        return {"ok": True, "id": "@" + mid}

    # Etiqueta avulsa
    def _hist_arq(self, mid) -> Path:
        return self.pasta / "historico" / f"{slug(str(mid).lstrip('@'))}.json"

    def _hist(self, mid) -> list:
        a = self._hist_arq(mid)
        try:
            with trava_arquivo(a):
                return json.loads(a.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []

    def imprimir(self, mid: str, linhas, copias=1, registrar=True) -> dict:
        """Uma etiqueta por linha ({campo: valor}); "_copias" na linha sobrepõe `copias`."""
        d = self._ler(mid)
        if not self._enviar:
            return {"ok": False, "erro": SEM_IMPRESSORA}
        if not isinstance(linhas, list) or not linhas:
            return {"ok": False, "erro": "Nenhuma etiqueta para imprimir."}
        if len(linhas) > MAX_LINHAS_AVULSA:
            return {"ok": False, "erro": f"Máximo de {MAX_LINHAS_AVULSA} etiquetas por vez."}
        try:
            copias = max(1, min(MAX_COPIAS, int(copias)))
        except (TypeError, ValueError):
            copias = 1
        ids = [c["id"] for c in d["campos"]]
        etq = []
        for l in linhas:
            if not isinstance(l, dict):
                continue
            campos = {k: str(l.get(k, ""))[:120] for k in ids}
            proprio = str(l.get("_copias") or "")
            n = max(1, min(MAX_COPIAS, int(proprio))) if proprio.isdigit() else copias
            z = motor.zpl_etiqueta(d["layout"], campos, None, [], {})   # gera tudo antes de enviar
            etq += [z] * n
        if not etq:
            return {"ok": False, "erro": "Nenhuma etiqueta para imprimir."}
        destino = self._enviar("".join(etq))
        if registrar:
            a = self._hist_arq(mid)
            with trava_arquivo(a):                     # ler-alterar-gravar sob a trava
                h = self._hist(mid)
                h.append({"quando": time.strftime("%d/%m %H:%M"), "etiquetas": len(etq), "linhas": linhas[:200]})
                try:
                    a.parent.mkdir(parents=True, exist_ok=True)
                    gravar_bytes(a, json.dumps(h[-MAX_HIST:], ensure_ascii=False).encode("utf-8"))
                except OSError:
                    pass
        return {"ok": True, "msg": f"{len(etq)} etiqueta(s) enviada(s) para {destino}.", "total": len(etq)}
