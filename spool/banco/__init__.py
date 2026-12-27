"""Banco: carrega as consultas, controla a permissão por módulo e chama o driver.

Os módulos nunca recebem conexão nem credenciais: recebem ``para_modulo(id)``, que só
executa as consultas da própria pasta (``<modulo>/``) ou as de ``comum/`` liberadas para
ele em ``-- modulos:``. Negação por padrão. ``hub/`` é do núcleo (``modulo="@hub"``).

Versão aberta: consultas em .sql e driver SQLite. O driver de produção e as credenciais
e consultas cifradas fazem parte da versão completa.
"""
import logging
import time
from pathlib import Path
from typing import Protocol

from ..seguranca import ler_consulta, montar_sql

log = logging.getLogger("spool")

NUCLEO = "@hub"


class Driver(Protocol):
    """Interface mínima de um driver: executa um SELECT já validado, só leitura."""

    def executar(self, sql: str, binds: list, timeout: int) -> tuple[list[str], list[tuple]]:
        ...


class Banco:
    def __init__(self, pasta_consultas: Path, driver: Driver):
        self.pasta = Path(pasta_consultas)
        self.driver = driver
        self._q: dict[str, dict] = {}
        self.recarregar()

    def recarregar(self) -> None:
        """Lê os .sql da pasta (subpasta = prefixo do nome). Consulta inválida é ignorada."""
        q = {}
        if not self.pasta.is_dir():
            log.warning(f"banco: pasta de consultas não encontrada ({self.pasta})")
        else:
            for arq in sorted(self.pasta.rglob("*.sql")):
                nome = arq.relative_to(self.pasta).with_suffix("").as_posix()
                try:
                    q[nome] = ler_consulta(nome, arq.read_text(encoding="utf-8-sig"))
                except (ValueError, OSError, UnicodeDecodeError) as e:
                    log.warning(f"banco: consulta ignorada {nome}: {e}")
        self._q = q

    def nomes(self) -> list[str]:
        return sorted(self._q)

    def pode(self, modulo: str, nome: str) -> bool:
        q = self._q.get(nome)
        if not q or not modulo:
            return False
        pasta = nome.split("/")[0]
        if pasta == "hub" or modulo.startswith("@") or modulo == "hub":
            return pasta == "hub" and modulo == NUCLEO     # consultas do núcleo: nunca de um módulo
        return pasta == modulo or (pasta == "comum" and modulo in q["modulos"])

    def consultar(self, modulo: str, nome: str, params=()) -> dict:
        if not self.pode(modulo, nome):
            log.warning(f"banco: '{modulo}' sem permissão para '{nome}'")
            raise PermissionError(f"Consulta não permitida: {nome}")
        q = self._q[nome]
        sql, binds = montar_sql(q["sql"], params)
        t0 = time.time()
        colunas, linhas = self.driver.executar(sql, binds, q["timeout"])
        log.info(f"banco: {modulo} → {nome} ({len(binds)} parâm., {len(linhas)} linhas, "
                 f"{time.time() - t0:.1f}s)")
        return {"colunas": list(colunas), "linhas": [tuple(l) for l in linhas]}

    def para_modulo(self, modulo: str):
        """A única coisa que um módulo recebe: consultar(nome, *params)."""
        def consultar(nome: str, *params) -> dict:
            return self.consultar(modulo, nome, params)
        return consultar


def linhas_dict(resultado: dict) -> list[dict]:
    colunas = resultado["colunas"]
    return [dict(zip(colunas, l)) for l in resultado["linhas"]]


from .nenhum import NenhumDriver, SemBanco  # noqa: E402,F401
from .sqlite import SQLiteDriver  # noqa: E402,F401
