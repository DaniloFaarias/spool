"""Ajustes feitos por quem expede: quantidade por item e edição dos volumes.

Funções puras: recebem os dados e devolvem cópias. Quem guarda e registra é a Expedição.
"""
from __future__ import annotations

import copy

MAX_QTD = 99_999                  # por item ou por linha de volume
MAX_VOLUMES = 2_000
MAX_MOTIVO = 200
# base → (coluna da consulta, nome na tela)
BASES = {"entregar": ("QTDE_ENTREGAR", "Saldo a entregar"),
         "original": ("QUANTIDADE", "Quantidade do pedido"),
         "embalada": ("QTDE_EMBALADA", "Quantidade embalada")}


def _chave(linha: dict, coluna: str):
    """Nome real da coluna na linha, sem diferença de caixa; None se não houver."""
    return next((k for k in linha if str(k).upper() == coluna), None)


def quantidade(v, onde: str = "quantidade") -> int:
    """Inteiro de 0 a MAX_QTD. Recusa em vez de adivinhar: o número vai para a etiqueta."""
    try:
        if isinstance(v, bool) or float(v) != int(float(v)):
            raise ValueError
        n = int(float(v))
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"{onde}: '{str(v)[:20]}' não é um número inteiro.") from None
    if not 0 <= n <= MAX_QTD:
        raise ValueError(f"{onde}: use de 0 a {MAX_QTD}.")
    return n


def limpar_motivo(motivo) -> str:
    return " ".join(str(motivo or "").split())[:MAX_MOTIVO]


# ── quantidade por item ──────────────────────────────────────────────────
def bases_disponiveis(itens: list) -> list[dict]:
    """Bases que a consulta (ou planilha) deste pedido traz."""
    if not itens:
        return []
    return [{"id": b, "nome": nome} for b, (col, nome) in BASES.items() if _chave(itens[0], col) is not None]


def ajustar_itens(itens: list, base: str, quantidades: dict | None, ler) -> list[dict]:
    """Cópia dos itens com QTDE_ENTREGAR trocada pela base e, por cima, pelas quantidades digitadas.

    quantidades: {posição do item: quantidade}. ler(linha) → quantidade normal do item.
    """
    if base not in BASES:
        raise ValueError(f"Base de quantidade inválida: '{str(base)[:20]}'.")
    if base != "entregar" and base not in {b["id"] for b in bases_disponiveis(itens)}:
        raise ValueError(f"Este pedido não traz a coluna {BASES[base][0]}.")
    if quantidades is not None and not isinstance(quantidades, dict):
        raise ValueError("Quantidades inválidas.")
    digitadas = {}
    for i, q in (quantidades or {}).items():
        try:
            pos = int(i)
        except (TypeError, ValueError):
            raise ValueError(f"Item inválido: '{str(i)[:20]}'.") from None
        if not 0 <= pos < len(itens):
            raise ValueError(f"Item {pos + 1} não existe neste pedido.")
        digitadas[pos] = quantidade(q, f"Item {pos + 1}")
    saida = []
    for i, l in enumerate(itens):
        novo = dict(l)
        if i in digitadas:
            q = digitadas[i]
        elif base == "entregar":
            q = ler(l)
        else:
            q = ler({"QTDE_ENTREGAR": l[_chave(l, BASES[base][0])] or 0})
        novo[_chave(l, "QTDE_ENTREGAR") or "QTDE_ENTREGAR"] = q
        saida.append(novo)
    return saida


# ── edição de volumes ────────────────────────────────────────────────────
def _resumo_itens(grade: list) -> tuple[str, str]:
    """Referência e descrição do volume no modo itens (a mesma regra de montar_itens)."""
    refs = list(dict.fromkeys(g.get("referencia") for g in grade))
    if len(refs) == 1:
        return refs[0], grade[0].get("descricao", "")
    return "DIVERSOS", f"{len(refs)} itens"


def editar_volumes(volumes: list, edicao: list, tamanhos: list) -> list[dict]:
    """Volumes novos a partir dos atuais, ainda sem renumerar (ver expedicao.numerar).

    edicao: a lista final, em ordem: [{"de": número do volume de origem, "linhas": [...]}].
      linhas: uma quantidade por linha da grade do volume de origem, na mesma ordem; número, ou
      {tamanho: quantidade} se a linha tem tamanhos. Sem "linhas", o volume fica como está.
      O mesmo "de" pode aparecer mais de uma vez: é assim que se divide um volume.
    Linha zerada sai; volume sem nada sai; volume que não aparece na edição foi tirado.
    """
    if not isinstance(edicao, list) or not all(isinstance(e, dict) for e in edicao):
        raise ValueError("Edição de volumes inválida.")
    if len(edicao) > MAX_VOLUMES:
        raise ValueError(f"No máximo {MAX_VOLUMES} volumes por pedido.")
    por_vol = {int(v["vol"]): v for v in volumes}
    saida = []
    for e in edicao:
        try:
            origem = por_vol[int(e.get("de"))]
        except (TypeError, ValueError, KeyError):
            raise ValueError(f"Volume inexistente: {str(e.get('de'))[:20]}.") from None
        v = copy.deepcopy(origem)
        linhas = e.get("linhas")
        if linhas is None or not v.get("grade"):
            saida.append(v)
            continue
        if not isinstance(linhas, list) or len(linhas) != len(v["grade"]):
            raise ValueError(f"Volume {origem['vol']}: a edição não bate com as linhas do volume. Abra de novo.")
        extra = v.setdefault("extra", {})
        aceitos = {str(t) for t in (extra.get("tamanhos") or tamanhos or [])}
        grade = []
        for g, q in zip(v["grade"], linhas):
            onde = f"Volume {origem['vol']}, {g.get('cor') or g.get('referencia') or 'linha'}"
            if g.get("tams"):
                if not isinstance(q, dict):
                    raise ValueError(f"{onde}: informe a quantidade por tamanho.")
                fora = [t for t in q if str(t) not in aceitos and str(t) not in g["tams"]]
                if fora:
                    raise ValueError(f"{onde}: tamanho {str(fora[0])[:10]} não existe neste volume.")
                g["tams"] = {str(t): n for t, x in q.items() if (n := quantidade(x, f"{onde} {t}"))}
                g["tt"] = sum(g["tams"].values())
            else:
                g["tt"] = quantidade(q, onde)
            if g["tt"]:
                grade.append(g)
        if not grade:
            continue
        era_padrao = (extra.get("referencia"), extra.get("descricao")) == _resumo_itens(v["grade"])
        v["grade"], v["total"] = grade, sum(g["tt"] for g in grade)
        if era_padrao and grade[0].get("referencia"):
            extra["referencia"], extra["descricao"] = _resumo_itens(grade)
        saida.append(v)
    if not saida:
        raise ValueError("A edição tiraria todos os volumes do pedido.")
    return saida
