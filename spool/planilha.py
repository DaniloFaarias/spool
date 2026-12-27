"""Importação de pedidos por planilha (.csv, .xlsx, .xlsm) → linhas de comum/pedido_itens.

Pacote Essencial, sem ERP: a planilha faz o papel da consulta. Cada linha vira um dict
com as colunas em MAIÚSCULAS, pronto para Expedicao.processar_linhas().
openpyxl é opcional e só é importado para ler Excel.
"""
from __future__ import annotations

import csv
import datetime as _dt
import io
import re
import unicodedata
from pathlib import Path

COLUNAS = ["PEDIDO", "PEDIDO_CLIENTE", "CLIENTE", "REFERENCIA", "DESCRICAO", "COR", "TAMANHO",
           "EAN", "UNIDADE", "QUANTIDADE", "QTDE_ENTREGAR"]
OPCIONAIS = ["LOTE", "VALIDADE"]                  # entram só se a planilha tiver
MAX_LINHAS = 5000
MAX_BYTES = 20 * 1024 * 1024
MAX_ERROS = 20
# avisos da última chamada de ler() (ex.: "1.200" lido como mil e duzentos); ler_com_avisos() é o caminho seguro entre threads
ultimos_avisos: list[str] = []

# cabeçalho normalizado (sem acento, minúsculo, só letras e números) → coluna
SINONIMOS = {
    "PEDIDO": ["pedido", "numeropedido", "numerodopedido", "nropedido", "nrpedido", "pedidointerno", "numero"],
    "PEDIDO_CLIENTE": ["pedidocliente", "pedidodocliente", "pedcliente", "pedidocli", "oc", "ordemdecompra",
                       "ordemcompra", "numerooc"],
    "CLIENTE": ["cliente", "nomecliente", "nomedocliente", "destinatario", "razaosocial"],
    "REFERENCIA": ["referencia", "ref", "produto", "codigo", "codigoproduto", "codigodoproduto", "codproduto", "sku"],
    "DESCRICAO": ["descricao", "desc", "descricaoproduto", "descricaodoproduto", "nomeproduto", "nomedoproduto"],
    "COR": ["cor", "cores"],
    "TAMANHO": ["tamanho", "tam", "tm"],
    "EAN": ["ean", "ean13", "gtin", "gtin13", "codigodebarras", "codigobarras", "codbarras"],
    "UNIDADE": ["unidade", "un", "und", "unid"],
    "QUANTIDADE": ["quantidade", "qtd", "qtde", "qt", "quant", "pecas"],
    "QTDE_ENTREGAR": ["qtdeentregar", "qtdentregar", "qtdeaentregar", "qtdaentregar", "quantidadeentregar",
                      "quantidadeaentregar", "aentregar", "entregar", "saldo", "saldoentregar"],
    "LOTE": ["lote"],
    "VALIDADE": ["validade", "vencimento", "datavalidade", "dtvalidade", "datadevalidade"],
}
# planilhas da tela Cadastros: tipo → campo → cabeçalhos aceitos
CADASTROS = {
    "caixas": {
        "referencia": SINONIMOS["REFERENCIA"] + ["suareferencia"],
        "tamanho": SINONIMOS["TAMANHO"],
        "quantidade": ["quantidadeporcaixa", "qtdporcaixa", "qtdeporcaixa", "qtdcaixa", "qtdecaixa", "pecasporcaixa",
                       "porcaixa", "capacidade", "caixa"] + SINONIMOS["QUANTIDADE"],
    },
    "cores": {
        "referencia": SINONIMOS["REFERENCIA"] + ["suareferencia"],
        "cor": SINONIMOS["COR"] + ["suacor"],
        "referencia_cliente": ["referenciacliente", "referenciadocliente", "refcliente", "refdocliente", "codigocliente",
                               "codigodocliente", "artigo", "artigocliente", "artigodocliente"],
        "cor_cliente": ["corcliente", "cordocliente", "codigocor", "codigodacor", "codigocorcliente"],
    },
}
_MAPA = {s: col for col, lista in SINONIMOS.items() for s in lista}


def norm_cabecalho(t) -> str:
    """'Código de barras ' → 'codigodebarras'."""
    t = unicodedata.normalize("NFD", str(t or "")).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]", "", t.lower())


def coluna_de(cabecalho) -> str:
    """Cabeçalho da planilha → coluna padrão ('' se desconhecido)."""
    return _MAPA.get(norm_cabecalho(cabecalho), "")


# ── valores ──────────────────────────────────────────────────────────────
def _texto(v) -> str:
    """Célula → texto: 100001.0 vira '100001'; data vira dd/mm/aaaa."""
    if v is None:
        return ""
    if isinstance(v, bool):
        return "SIM" if v else "NAO"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    if isinstance(v, _dt.datetime):
        v = v.date()
    if isinstance(v, _dt.date):
        return v.strftime("%d/%m/%Y")
    return str(v).strip()


def _inteiro(v, nome: str, minimo: int, avisos: list | None = None) -> int:
    """Quantidade inteira ('12', '12,0', '1.200', 12.0); senão ValueError.

    '1.200' segue a regra brasileira (mil e duzentos) e entra em avisos, se a lista vier.
    """
    if isinstance(v, bool):
        raise ValueError(f"{nome} inválida")
    if isinstance(v, (int, float)):
        if v != int(v):
            raise ValueError(f"{nome} deve ser inteira ({v})")
        n = int(v)
    else:
        t = str(v).strip().replace(" ", "")
        if re.fullmatch(r"\d{1,3}(\.\d{3})+", t):      # 1.200 = mil e duzentos
            t = t.replace(".", "")
            if avisos is not None:
                avisos.append(f"{nome} '{v}' lida como {int(t)} (ponto como separador de milhar); confira")
        t = t.replace(",", ".")
        try:
            f = float(t)
        except ValueError:
            raise ValueError(f"{nome} não é número ('{v}')") from None
        if f != f or f != int(f):
            raise ValueError(f"{nome} deve ser inteira ('{v}')")
        n = int(f)
    if n < minimo:
        raise ValueError(f"{nome} deve ser maior que zero" if minimo > 0 else f"{nome} não pode ser negativa")
    return n


# ── leitura ──────────────────────────────────────────────────────────────
def _decodificar(dados: bytes) -> str:
    if dados.startswith(b"\xef\xbb\xbf"):
        return dados[3:].decode("utf-8")
    try:
        return dados.decode("utf-8")
    except UnicodeDecodeError:
        return dados.decode("cp1252", errors="replace")


def _delimitador(texto: str) -> str:
    for linha in texto.splitlines():
        if linha.strip():
            contagem = {d: linha.count(d) for d in (";", ",", "\t")}
            melhor = max(contagem, key=contagem.get)
            return melhor if contagem[melhor] else ";"
    return ";"


def _linhas_csv(arq: Path):
    """(número da linha no arquivo, células)."""
    texto = _decodificar(arq.read_bytes())
    leitor = csv.reader(io.StringIO(texto, newline=""), delimiter=_delimitador(texto))
    try:
        for celulas in leitor:
            yield leitor.line_num, celulas
    except csv.Error as e:
        raise ValueError(f"CSV ilegível perto da linha {leitor.line_num}: {e}") from None


def _linhas_excel(arq: Path):
    try:
        import openpyxl     # opcional
    except ImportError:
        raise RuntimeError("Para ler Excel instale o openpyxl (pip install openpyxl) "
                           "ou salve a planilha como CSV.") from None
    try:
        wb = openpyxl.load_workbook(str(arq), read_only=True, data_only=True)
    except Exception as e:
        raise ValueError(f"Excel ilegível: {e}") from None
    try:
        ws = wb.active
        for i, celulas in enumerate(ws.iter_rows(values_only=True), 1):
            yield i, list(celulas)
    finally:
        wb.close()


def ler(caminho) -> list[dict]:
    """Planilha de pedido → lista de dicts com as colunas de comum/pedido_itens.

    QUANTIDADE é obrigatória (inteira > 0); QTDE_ENTREGAR = QUANTIDADE quando falta.
    Linhas vazias são ignoradas. Erros de linha juntos numa ValueError.
    Excel sem openpyxl → RuntimeError. Avisos da leitura ficam em ``ultimos_avisos``.
    """
    global ultimos_avisos
    ultimos_avisos = []
    linhas, ultimos_avisos = ler_com_avisos(caminho)
    return linhas


def ler_com_avisos(caminho) -> tuple[list[dict], list[str]]:
    """Como ler(), mas devolve (linhas, avisos). Avisos: "Linha N: ..." (ex.: '1.200' lido como 1200)."""
    lidas = _ler(caminho)
    return [l for _, l, _ in lidas], [a for _, _, avs in lidas for a in avs]


def ler_pedidos(caminho) -> list[dict]:
    """Planilha com um ou vários pedidos → [{"pedido", "linhas", "avisos"}], na ordem em que aparecem.

    Linha sem número só é aceita quando a planilha tem um pedido só (é dele).
    """
    lidas = _ler(caminho)
    numeros = list(dict.fromkeys(l["PEDIDO"] for _, l, _ in lidas if l["PEDIDO"]))
    if not numeros:
        raise ValueError("A planilha não diz o número do pedido (coluna PEDIDO).")
    sem = [str(n) for n, l, _ in lidas if not l["PEDIDO"]]
    if sem and len(numeros) > 1:
        raise ValueError(f"Linha(s) sem número de pedido: {', '.join(sem[:10])}{' …' if len(sem) > 10 else ''}.")
    grupos = {n: {"pedido": n, "linhas": [], "avisos": []} for n in numeros}
    for _, l, avs in lidas:
        g = grupos[l["PEDIDO"] or numeros[0]]
        g["linhas"].append(l)
        g["avisos"] += avs
    return list(grupos.values())


def ler_cadastro(caminho, tipo) -> list[dict]:
    """Planilha de cadastro ("caixas" ou "cores") → linhas para nucleo.cadastros. Erros juntos numa ValueError."""
    from spool.nucleo.cadastros import MAX_LINHAS as maximo, chave, nome, validar_linha
    if tipo not in CADASTROS:
        raise ValueError("Cadastro inválido.")
    campos = CADASTROS[tipo]
    colunas, saida, vistas, erros = None, [], {}, []
    for num, celulas in _abrir(caminho):
        valores = list(celulas)
        if not any(_texto(c) for c in valores):
            continue
        if colunas is None:
            colunas = {}
            for i, c in enumerate(valores):
                campo = next((k for k, nomes in campos.items() if norm_cabecalho(_texto(c)) in nomes), "")
                if campo and campo not in colunas.values():
                    colunas[i] = campo
            tem = set(colunas.values())
            if tipo == "caixas" and not {"referencia", "quantidade"} <= tem:
                raise ValueError("A planilha precisa das colunas REFERENCIA e QUANTIDADE POR CAIXA (TAMANHO é opcional).")
            if tipo == "cores" and not (tem & {"referencia", "cor"} and tem & {"referencia_cliente", "cor_cliente"}):
                raise ValueError("A planilha precisa das colunas REFERENCIA e COR (as suas) e de "
                                 "REFERENCIA DO CLIENTE ou COR DO CLIENTE.")
            continue
        try:
            bruto = {campo: valores[i] if i < len(valores) else None for i, campo in colunas.items()}
            data = next((c for c, v in bruto.items() if isinstance(v, (_dt.date, _dt.datetime))), None)
            if data:                                    # o Excel troca 10-12 por 10/dez
                raise ValueError(f"{data} virou data no Excel; formate a coluna como texto")
            linha = {c: _texto(v) for c, v in bruto.items()}
            if tipo == "caixas":
                if not linha["quantidade"]:
                    raise ValueError("quantidade por caixa vazia")
                linha["quantidade"] = _inteiro(bruto["quantidade"], "quantidade por caixa", 1)
            linha = validar_linha(tipo, linha)
            k = chave(tipo, linha)
            if k in vistas and vistas[k] != linha:
                raise ValueError(f"{nome(tipo, linha)} aparece duas vezes com valores diferentes")
            if k not in vistas:
                vistas[k] = linha
                saida.append(linha)
            if len(saida) > maximo:
                raise OverflowError
        except OverflowError:
            raise ValueError(f"No máximo {maximo} linhas por cadastro.") from None
        except ValueError as e:
            erros.append(f"Linha {num}: {str(e).rstrip('.')}.")
    if erros:
        resto = len(erros) - MAX_ERROS
        raise ValueError(f"Nada foi importado. A planilha tem {len(erros)} erro(s):\n" + "\n".join(erros[:MAX_ERROS])
                         + (f"\n… e mais {resto} erro(s)." if resto > 0 else ""))
    if not saida:
        raise ValueError("Planilha vazia.")
    return saida


def _abrir(caminho):
    """Confere o arquivo e devolve (número da linha, células) de CSV ou Excel."""
    arq = Path(caminho)
    if not arq.is_file():
        raise FileNotFoundError(f"Planilha não encontrada: {arq}")
    if arq.stat().st_size > MAX_BYTES:
        raise ValueError(f"Planilha grande demais (máximo {MAX_BYTES // (1024 * 1024)} MB).")
    ext = arq.suffix.lower()
    if ext == ".csv":
        return _linhas_csv(arq)
    if ext in (".xlsx", ".xlsm"):
        return _linhas_excel(arq)
    raise ValueError(f"Formato não suportado: '{ext or arq.name}' (use .csv, .xlsx ou .xlsm).")


def _ler(caminho) -> list[tuple[int, dict, list[str]]]:
    """[(número da linha, linha, avisos da linha)]."""
    fonte = _abrir(caminho)
    mapa: dict[int, str] | None = None
    saida, erros = [], []
    for num, celulas in fonte:
        valores = list(celulas)
        if not any(_texto(c) for c in valores):
            continue                                    # linha vazia
        if mapa is None:                                # primeira linha com conteúdo = cabeçalho
            mapa = {}
            for i, c in enumerate(valores):
                col = coluna_de(_texto(c))
                if col and col not in mapa.values():
                    mapa[i] = col
            if "QUANTIDADE" not in mapa.values():
                raise ValueError(f"Coluna de quantidade não encontrada no cabeçalho (linha {num}). "
                                 f"Use: {';'.join(COLUNAS)}.")
            if "REFERENCIA" not in mapa.values() and "EAN" not in mapa.values():
                raise ValueError(f"Coluna de referência ou EAN não encontrada no cabeçalho (linha {num}).")
            continue
        if len(saida) >= MAX_LINHAS:
            raise ValueError(f"No máximo {MAX_LINHAS} linhas por planilha.")
        bruto = {col: (valores[i] if i < len(valores) else None) for i, col in mapa.items()}
        try:
            avisos_linha = []
            linha = _linha(bruto, avisos_linha)
            saida.append((num, linha, [f"Linha {num}: {a}." for a in avisos_linha]))
        except ValueError as e:
            erros.append(f"Linha {num}: {e}.")
    if mapa is None:
        raise ValueError("Planilha vazia.")
    if erros:
        resto = len(erros) - MAX_ERROS
        texto = "\n".join(erros[:MAX_ERROS]) + (f"\n… e mais {resto} erro(s)." if resto > 0 else "")
        raise ValueError(f"Planilha com {len(erros)} erro(s):\n{texto}")
    if not saida:
        raise ValueError("Planilha sem itens.")
    return saida


def _linha(bruto: dict, avisos: list | None = None) -> dict:
    linha = {c: _texto(bruto.get(c)) for c in COLUNAS}
    for c in OPCIONAIS:
        if c in bruto:
            linha[c] = _texto(bruto[c])
    ean = linha["EAN"]
    if re.fullmatch(r"\d+([.,]\d+)?[eE]\+?\d+", ean):
        raise ValueError(f"EAN em notação científica ({ean}); formate a coluna como texto")
    if not linha["REFERENCIA"]:
        if not ean:
            raise ValueError("sem referência e sem EAN")
        linha["REFERENCIA"] = ean
    q = bruto.get("QUANTIDADE")
    if _texto(q) == "":
        raise ValueError("QUANTIDADE vazia")
    linha["QUANTIDADE"] = _inteiro(q, "QUANTIDADE", 1, avisos)
    e = bruto.get("QTDE_ENTREGAR")
    linha["QTDE_ENTREGAR"] = linha["QUANTIDADE"] if _texto(e) == "" else _inteiro(e, "QTDE_ENTREGAR", 0, avisos)
    return linha


# ── modelo ───────────────────────────────────────────────────────────────
EXEMPLO = [
    ["900001", "AT-2026-9001", "Atena Têxtil", "MD001", "Camiseta básica algodão", "PRETO", "M",
     "2000000000022", "PC", "12", ""],
    ["900001", "AT-2026-9001", "Atena Têxtil", "MD001", "Camiseta básica algodão", "PRETO", "G",
     "2000000000039", "PC", "12", ""],
    ["900001", "AT-2026-9001", "Atena Têxtil", "MD002", "Calça jeans reta", "AZUL", "P",
     "2000000000176", "PC", "6", "6"],
]


def modelo_csv(caminho) -> Path:
    """Grava uma planilha de exemplo (cabeçalho certo + 3 linhas), com ';' e UTF-8 com BOM (abre no Excel)."""
    arq = Path(caminho)
    if arq.suffix.lower() != ".csv":
        arq = arq.with_suffix(".csv")
    arq.parent.mkdir(parents=True, exist_ok=True)
    with arq.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(COLUNAS)
        w.writerows(EXEMPLO)
    return arq
