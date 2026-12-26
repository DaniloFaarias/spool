"""Driver SQLite: abre o arquivo só para leitura e só durante a consulta."""
import sqlite3
import time
from pathlib import Path
from urllib.parse import quote

# Ações que uma consulta pode fazer; qualquer outra é negada (escrita, ATTACH, PRAGMA...).
_PERMITIDO = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION,
              getattr(sqlite3, "SQLITE_RECURSIVE", 33)}
_FUNCOES_NEGADAS = {"load_extension", "readfile", "writefile", "edit", "fts3_tokenizer"}


def _autorizar(acao, arg1, arg2, banco, gatilho):
    if acao not in _PERMITIDO:
        return sqlite3.SQLITE_DENY
    if acao == sqlite3.SQLITE_FUNCTION and (arg2 or "").lower() in _FUNCOES_NEGADAS:
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK


class SQLiteDriver:
    def __init__(self, arquivo: Path):
        self.arquivo = Path(arquivo)

    def _uri(self) -> str:
        caminho = quote(self.arquivo.resolve().as_posix(), safe="/:")
        return f"file:{caminho}?mode=ro"

    def executar(self, sql: str, binds: list, timeout: int) -> tuple[list[str], list[tuple]]:
        if not self.arquivo.is_file():
            raise FileNotFoundError(f"banco não encontrado: {self.arquivo}")
        con = sqlite3.connect(self._uri(), uri=True, timeout=min(timeout, 10))
        try:
            con.execute("PRAGMA query_only=ON")             # garantia extra além do mode=ro
            con.setlimit(sqlite3.SQLITE_LIMIT_ATTACHED, 0)   # sem ATTACH (criaria arquivo)
            con.set_authorizer(_autorizar)                  # só leitura, ação por ação
            limite = time.monotonic() + timeout
            con.set_progress_handler(lambda: 1 if time.monotonic() > limite else 0, 10000)
            try:
                cur = con.execute(sql, binds)
                colunas = [d[0] for d in cur.description or ()]
                linhas = [tuple(r) for r in cur.fetchall()]
            except sqlite3.OperationalError as e:
                if time.monotonic() > limite:
                    raise TimeoutError(f"consulta passou de {timeout}s") from e
                raise
        finally:
            con.close()
        return colunas, linhas
