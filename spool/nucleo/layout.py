"""Layout da etiqueta de cada módulo: carregar, salvar, restaurar e validar.

Padrão: modulos/<id>/layout.json (nunca é alterado).
Editado: <dados>/layouts/<id>.json; ao salvar, o anterior fica em <id>.bak.json.
"""
from __future__ import annotations

import copy
import json
import logging
import os
import re
import shutil
from pathlib import Path

from .modulos import RE_CAMPO, validar_id

log = logging.getLogger("spool")

VERSAO_LAYOUT = 3
MAX_ELEMENTOS = 300
TIPOS = ("texto", "barcode", "qrcode", "caixa", "linha", "circulo", "imagem", "tabela")
# reserva; quem quiser a lista do motor passa simbologias= no construtor
SIMBOLOGIAS = ("code128", "code39", "ean13", "itf")
TABELA_PADRAO = {"w": 730, "h_cab": 34, "h_lin": 36, "w_cor": 100, "w_total": 185,
                 "f_tit": 24, "f_cab": 0, "f_cor": 30, "f_val": 32}
RE_COND = re.compile(r"^[a-z0-9_]{1,30}$")
# id e grupo de elemento: a interface usa em seletores e atributos, nada além disto
RE_ID_ELEMENTO = re.compile(r"^[A-Za-z0-9_-]{1,40}$")

LAYOUT_BRANCO = {
    "versao": VERSAO_LAYOUT, "largura": 800, "altura": 560,
    "global": {"escala": 1.0, "desloc_x": 0, "desloc_y": 0},
    "elementos": [{"id": "moldura", "tipo": "caixa", "nome": "Moldura", "x": 16, "y": 16,
                   "w": 768, "h": 528, "esp": 3, "preenchido": False}],
}


def _num(v, padrao=0.0, lo=-5000.0, hi=5000.0) -> float:
    if isinstance(v, bool):
        v = padrao
    try:
        v = float(v)
    except (TypeError, ValueError):
        v = padrao
    if v != v:                                   # NaN
        v = padrao
    return max(lo, min(hi, v))


def _inteiro(v, padrao, lo, hi) -> int:
    return int(round(_num(v, padrao, lo, hi)))


def validar_layout(layout, campos_ok=None, simbologias=SIMBOLOGIAS) -> dict:
    """Confere e normaliza o layout (tipos, números, limites). Erro de estrutura → ValueError.

    campos_ok: ids de campo aceitos; None aceita qualquer id a-z0-9_.
    """
    if not isinstance(layout, dict) or not isinstance(layout.get("elementos"), list):
        raise ValueError("Layout inválido.")
    if len(layout["elementos"]) > MAX_ELEMENTOS:
        raise ValueError("Elementos demais no layout.")

    def campo_ok(c) -> str:
        c = str(c or "")
        if campos_ok is not None:
            return c if c in campos_ok else ""
        return c if RE_CAMPO.match(c) else ""

    g = layout.get("global") if isinstance(layout.get("global"), dict) else {}
    limpo = {
        "versao": _inteiro(layout.get("versao", VERSAO_LAYOUT), VERSAO_LAYOUT, 1, 99),
        "largura": _inteiro(layout.get("largura", 800), 800, 100, 2000),
        "altura": _inteiro(layout.get("altura", 560), 560, 100, 2000),
        "global": {
            "escala": round(_num(g.get("escala", 1.0), 1.0, 0.3, 1.5), 3),
            "desloc_x": _inteiro(g.get("desloc_x", 0), 0, -400, 400),
            "desloc_y": _inteiro(g.get("desloc_y", 0), 0, -400, 400),
        },
        "elementos": [],
    }

    ids, tem_tabela = set(), False
    for i, e in enumerate(layout["elementos"]):
        if not isinstance(e, dict) or e.get("tipo") not in TIPOS:
            raise ValueError(f"Elemento {i + 1} inválido.")
        tipo = e["tipo"]
        eid = str(e.get("id") or "")
        if not RE_ID_ELEMENTO.match(eid):
            eid = f"e{i + 1}"
        base, n = eid[:34], 1
        while eid in ids:                           # repetido: sufixo numérico, sem passar de 40
            n += 1
            eid = f"{base}_{n}"
        ids.add(eid)
        el = {"id": eid, "tipo": tipo, "nome": str(e.get("nome", ""))[:60],
              "x": _inteiro(e.get("x", 0), 0, -5000, 5000), "y": _inteiro(e.get("y", 0), 0, -5000, 5000)}
        if e.get("grupo") and RE_ID_ELEMENTO.match(str(e["grupo"])):
            el["grupo"] = str(e["grupo"])
        if e.get("cond") and RE_COND.match(str(e["cond"])):
            el["cond"] = str(e["cond"])

        if tipo == "caixa":
            el.update(w=_inteiro(e.get("w", 10), 10, 1, 2000), h=_inteiro(e.get("h", 10), 10, 1, 2000),
                      esp=_inteiro(e.get("esp", 1), 1, 1, 500), preenchido=bool(e.get("preenchido")))
        elif tipo == "linha":
            # linha reta: w = comprimento, orient H (horizontal) ou V (vertical), como no motor
            orient = str(e.get("orient") or "H").upper()
            el.update(w=_inteiro(e.get("w", 100), 100, 1, 2000), esp=_inteiro(e.get("esp", 2), 2, 1, 100),
                      orient=orient if orient in ("H", "V") else "H")
        elif tipo == "circulo":
            el.update(d=_inteiro(e.get("d", 10), 10, 2, 2000), esp=_inteiro(e.get("esp", 1), 1, 1, 500),
                      preenchido=bool(e.get("preenchido")))
        elif tipo == "texto":
            align = str(e.get("align") or "L")
            el.update(fonte=_inteiro(e.get("fonte", 20), 20, 5, 500),
                      larg=_inteiro(e.get("larg") or e.get("fonte", 20), 20, 5, 500),
                      campo=campo_ok(e.get("campo")), texto=str(e.get("texto", ""))[:120],
                      fb=_inteiro(e.get("fb", 0), 0, 0, 2000),
                      align=align if align in ("L", "C", "R", "J") else "L",
                      invertido=bool(e.get("invertido")))
        elif tipo == "tabela":
            if tem_tabela:
                continue                            # uma tabela por etiqueta
            tem_tabela = True
            P = TABELA_PADRAO
            el.update({k: _inteiro(e.get(k, P[k]), P[k], 0, 2000) for k in P}, sep=bool(e.get("sep", True)))
        elif tipo == "imagem":
            w, h = _inteiro(e.get("w", 100), 100, 8, 2000), _inteiro(e.get("h", 50), 50, 8, 2000)
            hw, hh = _inteiro(e.get("hw", w), w, 8, 2000), _inteiro(e.get("hh", h), h, 8, 2000)
            hx = str(e.get("hex") or "").upper()
            # bitmap monocromático (1 = preto): tamanho tem de bater com hw x hh
            if len(hx) != ((hw + 7) // 8) * hh * 2 or not set(hx) <= set("0123456789ABCDEF"):
                hx = ""
            src = str(e.get("src") or "")
            if len(src) > 800000 or not src.startswith("data:image/"):
                src = ""
            el.update(w=w, h=h, hw=hw, hh=hh, hex=hx, src=src, limiar=_inteiro(e.get("limiar", 50), 50, 0, 100),
                      dither=bool(e.get("dither")), inv=bool(e.get("inv")))
        elif tipo == "barcode":
            simb = str(e.get("simb") or "code128")
            el.update(campo=campo_ok(e.get("campo")), texto=str(e.get("texto", ""))[:120],
                      simb=simb if simb in simbologias else "code128",
                      h=_inteiro(e.get("h", 60), 60, 10, 500), modulo=_inteiro(e.get("modulo", 2), 2, 1, 10),
                      legenda=bool(e.get("legenda")))
        else:   # qrcode
            nivel = str(e.get("nivel") or "M")
            el.update(campo=campo_ok(e.get("campo")), texto=str(e.get("texto", ""))[:120],
                      mag=_inteiro(e.get("mag", 4), 4, 1, 10), nivel=nivel if nivel in ("L", "M", "Q", "H") else "M")
        limpo["elementos"].append(el)
    return limpo


def _gravar_json(arq: Path, dados: dict):
    """Grava de forma atômica (temporário + os.replace)."""
    arq.parent.mkdir(parents=True, exist_ok=True)
    tmp = arq.with_name(arq.name + ".tmp")
    tmp.write_text(json.dumps(dados, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, arq)


class Layouts:
    """Layouts por módulo. modulos: objeto Modulos (ou a pasta modulos/) para achar o layout padrão."""

    def __init__(self, pasta_dados: Path, modulos=None, simbologias=SIMBOLOGIAS):
        self.pasta = Path(pasta_dados) / "layouts"
        if modulos is None or hasattr(modulos, "pasta"):
            self._pasta_modulos = Path(modulos.pasta) if modulos is not None else None
        else:
            self._pasta_modulos = Path(modulos)
        self.simbologias = tuple(simbologias)

    def validar(self, layout, campos_ok=None) -> dict:
        return validar_layout(layout, campos_ok, self.simbologias)

    def _arq(self, mid) -> Path:
        return self.pasta / f"{validar_id(mid)}.json"

    def _bak(self, mid) -> Path:
        return self.pasta / f"{validar_id(mid)}.bak.json"

    def padrao(self, mid) -> dict:
        """Layout padrão do módulo (layout.json); sem ele, uma moldura em branco."""
        mid = validar_id(mid)
        if self._pasta_modulos is not None:
            arq = self._pasta_modulos / mid / "layout.json"
            if arq.exists():
                try:
                    return self.validar(json.loads(arq.read_text(encoding="utf-8")))
                except (OSError, ValueError) as e:
                    log.warning(f"layout padrão de '{mid}' inválido ({e}); usando moldura em branco")
        return self.validar(copy.deepcopy(LAYOUT_BRANCO))

    def editado(self, mid) -> bool:
        return self._arq(mid).exists()

    def carregar(self, mid) -> dict:
        """Layout editado se houver (e for válido); senão o padrão."""
        arq = self._arq(mid)
        if arq.exists():
            try:
                return self.validar(json.loads(arq.read_text(encoding="utf-8")))
            except (OSError, ValueError) as e:
                log.warning(f"layout editado de '{mid}' ilegível ({e}); usando o padrão")
        return self.padrao(mid)

    def salvar(self, mid, layout) -> dict:
        """Valida e grava; o anterior vai para <id>.bak.json. Devolve o layout gravado."""
        limpo = self.validar(layout)
        arq = self._arq(mid)
        if arq.exists():
            shutil.copy2(arq, self._bak(mid))
        _gravar_json(arq, limpo)
        log.info(f"layout de '{mid}' salvo ({len(limpo['elementos'])} elementos)")
        return limpo

    def restaurar(self, mid) -> dict:
        """Volta ao padrão. O editado não some: vira <id>.bak.json."""
        arq = self._arq(mid)
        if arq.exists():
            os.replace(arq, self._bak(mid))
            log.info(f"layout de '{mid}' restaurado ao padrão")
        return self.padrao(mid)

    def desfazer(self, mid) -> dict:
        """Volta ao layout anterior (o .bak.json), trocando os dois de lugar."""
        bak, arq = self._bak(mid), self._arq(mid)
        if not bak.exists():
            raise LookupError("Não há layout anterior.")
        anterior = self.validar(json.loads(bak.read_text(encoding="utf-8")))
        if arq.exists():
            shutil.copy2(arq, bak)
        else:
            bak.unlink()
        _gravar_json(arq, anterior)
        return anterior
