"""Cadastros de cada cliente: quantidade por caixa e de-para de referência e cor.

Um arquivo por módulo, <dados>/cadastros/<id>.json, editado na tela Cadastros ou importado de planilha.
Sem arquivo, nada muda na expedição. Arquivo ilegível é erro, nunca "sem cadastro": o que sai daqui
define a caixa e o que o cliente lê na etiqueta.
"""
from __future__ import annotations

import json
import logging
import unicodedata
from pathlib import Path

from .ajustes import quantidade
from .expedicao import chave_tamanho
from .layout import _gravar_json
from .modulos import validar_id

log = logging.getLogger("spool")

MAX_LINHAS = 20_000
MAX_TEXTO = 60
CAMPOS = {"caixas": ("referencia", "tamanho", "quantidade"),
          "cores": ("referencia", "cor", "referencia_cliente", "cor_cliente")}
# faltou cadastro de um item: impede a impressão? (só vale se o cadastro tiver alguma linha)
EXIGIR_PADRAO = {"caixas": False, "cores": True}


def norm(t) -> str:
    """'  Azul  Bebê ' → 'AZUL BEBE': a comparação não depende de caixa, acento ou espaço."""
    t = unicodedata.normalize("NFD", str(t if t is not None else ""))
    return " ".join("".join(c for c in t if not unicodedata.combining(c)).upper().split())


def _tipo(tipo) -> str:
    if tipo not in CAMPOS:
        raise ValueError("Cadastro inválido.")
    return tipo


def chave(tipo: str, linha: dict) -> tuple[str, str]:
    return norm(linha.get("referencia")), norm(linha.get("tamanho" if tipo == "caixas" else "cor"))


def nome(tipo: str, linha: dict) -> str:
    return " ".join(x for x in (linha["referencia"], linha["tamanho" if tipo == "caixas" else "cor"]) if x)


def validar_linha(tipo: str, linha) -> dict:
    """Linha limpa, só com os campos do tipo; ValueError com o que falta."""
    _tipo(tipo)
    if not isinstance(linha, dict):
        raise ValueError("Linha inválida.")
    limpa = {}
    for c in CAMPOS[tipo]:
        if c == "quantidade":
            continue
        v = linha.get(c)
        limpa[c] = " ".join(str(v if v is not None else "").split())
        if len(limpa[c]) > MAX_TEXTO:
            raise ValueError(f"Texto com mais de {MAX_TEXTO} letras: '{limpa[c][:20]}…'.")
    if tipo == "caixas":
        if not limpa["referencia"]:
            raise ValueError("Informe a referência.")
        limpa["quantidade"] = quantidade(linha.get("quantidade"), "Quantidade por caixa")
        if limpa["quantidade"] < 1:
            raise ValueError("Quantidade por caixa: use 1 ou mais.")
        return limpa
    if not limpa["referencia"] and not limpa["cor"]:
        raise ValueError("Informe a sua referência, a sua cor ou as duas.")
    if not limpa["referencia_cliente"] and not limpa["cor_cliente"]:
        raise ValueError("Informe a referência ou a cor que o cliente usa.")
    if limpa["referencia_cliente"] and not limpa["referencia"]:
        raise ValueError("Para trocar a referência, informe a sua referência.")
    if limpa["cor_cliente"] and not limpa["cor"]:
        raise ValueError("Para trocar a cor, informe a sua cor.")
    return limpa


class Cadastro:
    """Os cadastros de um cliente, prontos para consulta."""

    def __init__(self, dados: dict):
        self.exigir = dados["exigir"]
        self.tem_caixas = bool(dados["caixas"])
        self._caixas = {chave("caixas", l): l["quantidade"] for l in dados["caixas"]}
        self._cores = {chave("cores", l): l for l in dados["cores"]}
        self._usa_ref = any(l["referencia_cliente"] for l in dados["cores"])
        self._usa_cor = any(l["cor_cliente"] for l in dados["cores"])

    def capacidade(self, referencia, tamanho="") -> int | None:
        """Quantidade por caixa: a do tamanho; senão a da referência; senão None (vale o máximo do cliente)."""
        r = norm(referencia)
        return self._caixas.get((r, norm(tamanho))) or self._caixas.get((r, ""))

    def do_cliente(self, referencia, cor) -> tuple[str, str]:
        """(referência, cor) que o cliente usa; "" no que não houver. O mais específico vence."""
        r, c = norm(referencia), norm(cor)
        ref_cli = next((l["referencia_cliente"] for k in ((r, c), (r, ""))
                        if (l := self._cores.get(k)) and l["referencia_cliente"]), "")
        cor_cli = next((l["cor_cliente"] for k in ((r, c), ("", c))
                        if (l := self._cores.get(k)) and l["cor_cliente"]), "") if c else ""
        return ref_cli, cor_cli

    def sem_cliente(self, referencia, cor) -> bool:
        """O de-para está em uso e falta algo para este item."""
        ref_cli, cor_cli = self.do_cliente(referencia, cor)
        return bool((self._usa_ref and not ref_cli) or (self._usa_cor and norm(cor) and not cor_cli))


class Cadastros:
    def __init__(self, pasta_dados: Path):
        self.pasta = Path(pasta_dados) / "cadastros"

    def _arq(self, mid) -> Path:
        return self.pasta / f"{validar_id(mid)}.json"

    # ── leitura ──────────────────────────────────────────────────────────
    def carregar(self, mid) -> dict:
        """{"caixas": [...], "cores": [...], "exigir": {...}}; vazio se o cliente não tem cadastro."""
        arq = self._arq(mid)
        try:
            bruto = json.loads(arq.read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            bruto = {}
        except (OSError, ValueError) as e:
            log.warning(f"cadastros de '{mid}' ilegíveis: {type(e).__name__}")
            raise ValueError(f"O arquivo de cadastros deste cliente está ilegível ({arq.name}). "
                             "Restaure uma cópia antes de expedir.") from None
        try:
            exigir = bruto.get("exigir") or {}
            return {**{t: [validar_linha(t, l) for l in bruto.get(t) or []] for t in CAMPOS},
                    "exigir": {t: bool(exigir.get(t, EXIGIR_PADRAO[t])) for t in CAMPOS}}
        except (ValueError, AttributeError, TypeError) as e:
            raise ValueError(f"O arquivo de cadastros deste cliente ({arq.name}) tem um erro: {e}") from None

    def obter(self, mid) -> Cadastro:
        return Cadastro(self.carregar(mid))

    # ── gravação ─────────────────────────────────────────────────────────
    def _gravar(self, mid, dados: dict) -> dict:
        tam = chave_tamanho([])
        dados["caixas"].sort(key=lambda l: (norm(l["referencia"]), l["tamanho"] != "", tam(l["tamanho"])))
        dados["cores"].sort(key=lambda l: chave("cores", l))
        _gravar_json(self._arq(mid), dados)
        return dados

    def salvar(self, mid, tipo, linha, antes=None) -> dict:
        """Inclui a linha, ou troca `antes` por ela. Chave que já existe é recusada, não sobrescrita."""
        nova, dados = validar_linha(_tipo(tipo), linha), self.carregar(mid)
        linhas, k = dados[tipo], chave(tipo, nova)
        if antes:
            velha = chave(tipo, antes)
            if not any(chave(tipo, l) == velha for l in linhas):
                raise ValueError("Esta linha não existe mais. Abra o cadastro de novo.")
            linhas = [l for l in linhas if chave(tipo, l) != velha]
        if any(chave(tipo, l) == k for l in linhas):
            raise ValueError(f"{nome(tipo, nova)} já está no cadastro. Use Editar.")
        if len(linhas) >= MAX_LINHAS:
            raise ValueError(f"No máximo {MAX_LINHAS} linhas por cadastro.")
        dados[tipo] = linhas + [nova]
        return self._gravar(mid, dados)

    def excluir(self, mid, tipo, linha) -> dict:
        dados = self.carregar(mid)
        k = chave(_tipo(tipo), linha if isinstance(linha, dict) else {})
        ficam = [l for l in dados[tipo] if chave(tipo, l) != k]
        if len(ficam) == len(dados[tipo]):
            raise ValueError("Esta linha não existe mais. Abra o cadastro de novo.")
        dados[tipo] = ficam
        return self._gravar(mid, dados)

    def exigir(self, mid, tipo, ligado) -> dict:
        dados = self.carregar(mid)
        dados["exigir"][_tipo(tipo)] = bool(ligado)
        return self._gravar(mid, dados)

    def importar(self, mid, tipo, linhas) -> tuple[dict, dict]:
        """Junta as linhas ao cadastro: inclui as novas e atualiza as que mudaram; não apaga nenhuma.

        Devolve (cadastros, {"novas", "alteradas", "iguais"}). Qualquer linha ruim → nada é gravado.
        """
        dados = self.carregar(mid)
        atuais = {chave(_tipo(tipo), l): l for l in dados[tipo]}
        n = {"novas": 0, "alteradas": 0, "iguais": 0}
        for l in linhas:
            l = validar_linha(tipo, l)
            velha = atuais.get(chave(tipo, l))
            n["novas" if velha is None else "iguais" if velha == l else "alteradas"] += 1
            atuais[chave(tipo, l)] = l
        if len(atuais) > MAX_LINHAS:
            raise ValueError(f"No máximo {MAX_LINHAS} linhas por cadastro.")
        dados[tipo] = list(atuais.values())
        return self._gravar(mid, dados), n
