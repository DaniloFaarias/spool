"""Validação das consultas e montagem dos parâmetros (só leitura).

Regras de cada consulta (arquivo .sql):
- só SELECT ou WITH, um comando só (sem ';'), sem palavras de escrita ou de controle;
- parâmetros: ``?`` = um valor; ``?*`` = lista de valores (cada um comparado como texto);
- cabeçalhos opcionais: ``-- modulos: a, b`` (quem pode usar) e ``-- timeout: N`` (segundos);
- nome no formato ``pasta/nome``, em minúsculas; consultas de ``comum/`` exigem ``-- modulos:``.
"""
import re

TIMEOUT_PADRAO = 30      # segundos por consulta ("-- timeout: N" muda, até TIMEOUT_MAX)
TIMEOUT_MAX = 120
MAX_PARAMS = 2000

_TOKEN = re.compile(r"\?\*|\?")
_PROIBIDO = re.compile(
    r"\b(INSERT|UPDATE|DELETE|MERGE|DROP|ALTER|CREATE|TRUNCATE|EXEC|EXECUTE|GRANT|REVOKE|DENY|INTO|"
    r"BACKUP|RESTORE|SHUTDOWN|DBCC|OPENROWSET|OPENDATASOURCE|BULK|WAITFOR|DECLARE|SET|USE|KILL|"
    r"RECONFIGURE|DISABLE|ENABLE|"
    r"ATTACH|DETACH|PRAGMA|VACUUM|REPLACE|LOAD_EXTENSION)\b"   # próprias do SQLite
    r"|\b(xp|sp|pragma)_\w+", re.I)
_NOME_OK = re.compile(r"[a-z0-9_]+/[a-z0-9_]+")
_CABECALHO = re.compile(r"\s*--\s*(modulos|timeout)\s*:\s*(.+)", re.I)


def _sem_comentarios(texto: str) -> str:
    texto = re.sub(r"/\*.*?\*/", " ", texto, flags=re.S)
    return "\n".join(l.split("--", 1)[0] for l in texto.splitlines())


def ler_consulta(nome: str, texto: str) -> dict:
    """Valida a consulta e devolve {"nome","texto","sql","modulos","timeout"}. Erro → ValueError."""
    if not _NOME_OK.fullmatch(nome or ""):
        raise ValueError(f"nome inválido '{nome}' (use pasta/nome, minúsculas)")
    texto = (texto or "").lstrip("\ufeff").replace("\r\n", "\n")
    modulos, timeout = [], TIMEOUT_PADRAO
    for l in texto.splitlines():
        m = _CABECALHO.match(l)
        if not m:
            continue
        if m.group(1).lower() == "modulos":
            modulos = [x.strip().lower() for x in m.group(2).split(",") if x.strip()]
        else:
            try:
                timeout = max(1, min(int(m.group(2).strip()), TIMEOUT_MAX))
            except ValueError:
                raise ValueError(f"{nome}: timeout inválido '{m.group(2).strip()}'") from None
    sql = _sem_comentarios(texto).strip().rstrip(";").strip()
    if not re.match(r"(SELECT|WITH)\b", sql, re.I):
        raise ValueError(f"{nome}: só SELECT ou WITH")
    if ";" in sql:
        raise ValueError(f"{nome}: um comando só (sem ';')")
    p = _PROIBIDO.search(sql)
    if p:
        raise ValueError(f"{nome}: palavra não permitida '{p.group(0)}'")
    if nome.split("/")[0] == "comum" and not modulos:
        raise ValueError(f"{nome}: consulta comum precisa de '-- modulos: ...'")
    return {"nome": nome, "texto": texto, "sql": sql, "modulos": modulos, "timeout": timeout}


def _simples(v) -> bool:
    return v is not None and not isinstance(v, (list, tuple, set, dict))


def montar_sql(sql: str, params) -> tuple:
    """Troca ? e ?* pelos parâmetros. Devolve (sql_final, binds). Erro → ValueError."""
    params, binds, i = list(params), [], 0

    def troca(m):
        nonlocal i
        if i >= len(params):
            raise ValueError("faltam parâmetros")
        v, tok = params[i], m.group(0)
        i += 1
        if tok == "?":
            if not _simples(v):
                raise ValueError("? espera um valor")
            binds.append(v)
            return "?"
        if not isinstance(v, (list, tuple)) or not v:
            raise ValueError("?* espera uma lista com valores")
        if not all(_simples(x) for x in v):
            raise ValueError("?* espera valores simples")
        binds.extend(str(x) for x in v)
        return ",".join(["CAST(? AS VARCHAR(100))"] * len(v))

    final = _TOKEN.sub(troca, sql)
    if i != len(params):
        raise ValueError("parâmetros a mais")
    if len(binds) > MAX_PARAMS:
        raise ValueError(f"mais de {MAX_PARAMS} parâmetros")
    return final, binds
