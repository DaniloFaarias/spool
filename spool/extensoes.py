"""Encaixe para extensões opcionais (por exemplo, a versão completa).

Se existir um pacote ``spool_completa`` importável, o Spool o carrega ao iniciar.
O pacote pode oferecer duas funções, ambas opcionais:

- ``drivers() -> dict``: tipos de banco extras, ``{"tipo": fabrica(banco_cfg, cfg) -> Driver}``;
- ``registrar(api, ext)``: recebe a ``SpoolAPI`` e um ``Extensoes`` para registrar
  ações (``ext.acao``), ouvir eventos (``ext.ouvir``) e somar interface (``ext.interface``).

Sem o pacote, nada muda: a versão aberta funciona sozinha.
"""
from __future__ import annotations

import importlib
import logging
import re

log = logging.getLogger("spool")

PACOTE = "spool_completa"
RE_NOME = re.compile(r"[a-z][a-z0-9_]{1,40}")


class Extensoes:
    """O que as extensões registraram nesta execução."""

    def __init__(self):
        self.acoes: dict = {}          # nome -> função(dados) -> dict
        self.travadas: set = set()     # ações que rodam uma de cada vez
        self.ouvintes: list = []       # função(evento, dados, resultado)
        self.js: list = []
        self.css: list = []
        self.edicao = "aberta"
        self.nomes: list = []          # extensões carregadas

    def acao(self, nome: str, funcao, travada: bool = False):
        if not RE_NOME.fullmatch(nome or ""):
            raise ValueError(f"nome de ação inválido: {nome!r}")
        self.acoes[nome] = funcao
        if travada:
            self.travadas.add(nome)

    def ouvir(self, funcao):
        self.ouvintes.append(funcao)

    def interface(self, js: str = "", css: str = ""):
        if js:
            self.js.append(js)
        if css:
            self.css.append(css)

    def avisar(self, evento: str, dados: dict, resultado: dict):
        """Repassa um evento a quem ouve; erro de um ouvinte nunca derruba a ação."""
        for f in self.ouvintes:
            try:
                f(evento, dados, resultado)
            except Exception:
                log.exception(f"extensão: ouvinte falhou no evento {evento}")


SEGREDOS = ("senha", "segredo", "token")


def sem_segredos(dados: dict) -> dict:
    """Cópia dos dados de uma ação sem os campos de senha: é o que os ouvintes recebem."""
    return {k: v for k, v in dados.items() if not any(s in str(k).lower() for s in SEGREDOS)}


def _pacote():
    try:
        return importlib.import_module(PACOTE)
    except ImportError:
        return None


def drivers() -> dict:
    """Tipos de banco oferecidos pelas extensões (vazio sem extensão)."""
    p = _pacote()
    f = getattr(p, "drivers", None) if p else None
    if f is None:
        return {}
    try:
        return dict(f() or {})
    except Exception:
        log.exception("extensão: falha ao listar drivers")
        return {}


def carregar(api) -> Extensoes:
    """Monta as extensões para esta API. Falha da extensão vira aviso no log, não erro."""
    ext = Extensoes()
    p = _pacote()
    if p is None:
        return ext
    f = getattr(p, "registrar", None)
    if f is None:
        return ext
    try:
        f(api, ext)
        ext.nomes.append(PACOTE)
        log.info(f"extensão carregada: {PACOTE} ({ext.edicao})")
    except Exception:
        log.exception(f"extensão {PACOTE}: falha ao registrar; seguindo sem ela")
        return Extensoes()
    return ext
