"""Driver "nenhum": o Spool trabalha só com planilha ([banco] tipo = "nenhum")."""
from __future__ import annotations


class SemBanco(LookupError):
    """Consulta pedida num Spool sem banco."""


class NenhumDriver:
    def executar(self, sql, binds, timeout):
        raise SemBanco("Este Spool trabalha só com planilha: não há banco configurado.")
