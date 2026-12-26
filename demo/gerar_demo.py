"""
gerar_demo.py: cria o banco SQLite de demonstração do Spool.

Todos os dados são fictícios. A empresa e os clientes têm nomes da mitologia grega,
e os códigos EAN usam o prefixo GS1 de uso interno (2xx), que nunca coincide com
um produto real.

Uso:
    python demo/gerar_demo.py                 # grava demo/spool_demo.sqlite
    python demo/gerar_demo.py caminho.sqlite  # grava em outro lugar

O resultado é sempre o mesmo (semente fixa), para que a demo e os testes sejam repetíveis.
"""
import random
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

SEMENTE = 2027
HOJE = date(2026, 12, 1)  # data-base fixa: a demo não muda com o relógio

ESQUEMA = """
CREATE TABLE empresa (
    id      INTEGER PRIMARY KEY,
    nome    TEXT NOT NULL,
    cidade  TEXT NOT NULL,
    uf      TEXT NOT NULL
);

-- Destinatários: cada um vira um módulo do Spool, com layout e regras próprias.
CREATE TABLE clientes (
    id               INTEGER PRIMARY KEY,
    codigo           TEXT NOT NULL UNIQUE,   -- id do módulo (minúsculas)
    nome             TEXT NOT NULL,
    setor            TEXT NOT NULL,          -- moda, autopecas, alimentos, cosmeticos
    grupo            TEXT NOT NULL,          -- varejo, distribuidor, ecommerce
    cidade           TEXT NOT NULL,
    uf               TEXT NOT NULL,
    copias_etiqueta  INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE produtos (
    id             INTEGER PRIMARY KEY,
    referencia     TEXT NOT NULL,
    descricao      TEXT NOT NULL,
    setor          TEXT NOT NULL,
    cor            TEXT,                     -- só moda
    tamanho        TEXT,                     -- só moda
    ean            TEXT NOT NULL UNIQUE,
    unidade        TEXT NOT NULL,
    peso_kg        REAL NOT NULL,
    controla_lote  INTEGER NOT NULL          -- 1 = estoque por lote e validade
);
CREATE INDEX ix_produtos_ref ON produtos(referencia);

CREATE TABLE pedidos (
    id              INTEGER PRIMARY KEY,
    numero          TEXT NOT NULL UNIQUE,    -- número interno
    cliente_id      INTEGER NOT NULL REFERENCES clientes(id),
    pedido_cliente  TEXT NOT NULL,           -- número no sistema do destinatário
    emissao         TEXT NOT NULL,
    previsao        TEXT NOT NULL,
    status          TEXT NOT NULL CHECK (status IN ('aberto', 'separacao', 'expedido'))
);

CREATE TABLE pedido_itens (
    id                   INTEGER PRIMARY KEY,
    pedido_id            INTEGER NOT NULL REFERENCES pedidos(id),
    produto_id           INTEGER NOT NULL REFERENCES produtos(id),
    quantidade           INTEGER NOT NULL CHECK (quantidade > 0),
    quantidade_entregue  INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE estoque (
    id          INTEGER PRIMARY KEY,
    produto_id  INTEGER NOT NULL REFERENCES produtos(id),
    lote        TEXT NOT NULL,
    validade    TEXT,
    endereco    TEXT NOT NULL,               -- rua-prédio-nível
    quantidade  INTEGER NOT NULL CHECK (quantidade >= 0)
);

CREATE TABLE caixas (
    id              INTEGER PRIMARY KEY,
    codigo          TEXT NOT NULL UNIQUE,
    descricao       TEXT NOT NULL,
    comprimento_cm  INTEGER NOT NULL,
    largura_cm      INTEGER NOT NULL,
    altura_cm       INTEGER NOT NULL,
    peso_max_kg     REAL NOT NULL
);
"""

EMPRESA = ("Argo Logística", "Campinas", "SP")

CLIENTES = [
    # codigo,   nome,                  setor,        grupo,          cidade,           uf,  cópias
    ("atena",   "Atena Têxtil",        "moda",       "varejo",       "São Paulo",      "SP", 2),
    ("hefesto", "Hefesto Autopeças",   "autopecas",  "distribuidor", "Belo Horizonte", "MG", 1),
    ("demeter", "Deméter Alimentos",   "alimentos",  "varejo",       "Curitiba",       "PR", 1),
    ("selene",  "Selene Cosméticos",   "cosmeticos", "ecommerce",    "Recife",         "PE", 1),
]

# Catálogo por setor: (descrição, unidade, peso em kg)
CATALOGO = {
    "moda": [
        ("Camiseta básica algodão", "PC", 0.18),
        ("Calça jeans reta", "PC", 0.55),
        ("Moletom com capuz", "PC", 0.62),
        ("Vestido midi viscose", "PC", 0.30),
        ("Bermuda sarja", "PC", 0.35),
    ],
    "autopecas": [
        ("Pastilha de freio dianteira", "JG", 1.10),
        ("Filtro de óleo", "UN", 0.35),
        ("Vela de ignição", "UN", 0.08),
        ("Amortecedor traseiro", "UN", 2.40),
        ("Correia dentada", "UN", 0.25),
        ("Lâmpada farol H4", "UN", 0.05),
    ],
    "alimentos": [
        ("Café torrado 500 g", "PC", 0.50),
        ("Arroz tipo 1 5 kg", "FD", 5.00),
        ("Azeite extravirgem 500 ml", "UN", 0.92),
        ("Biscoito integral 200 g", "PC", 0.20),
        ("Molho de tomate 340 g", "UN", 0.36),
    ],
    "cosmeticos": [
        ("Hidratante corporal 400 ml", "UN", 0.45),
        ("Shampoo 300 ml", "UN", 0.33),
        ("Protetor solar FPS 50", "UN", 0.22),
        ("Perfume floral 100 ml", "UN", 0.40),
        ("Batom matte", "UN", 0.03),
    ],
}

CORES = ["PRETO", "BRANCO", "AZUL", "VERDE", "AREIA"]
TAMANHOS = ["P", "M", "G", "GG"]

CAIXAS = [
    ("CX-P", "Caixa pequena", 30, 20, 15, 5.0),
    ("CX-M", "Caixa média", 40, 30, 25, 12.0),
    ("CX-G", "Caixa grande", 60, 40, 40, 25.0),
]


def ean13(base12: str) -> str:
    """Completa 12 dígitos com o dígito verificador do EAN-13."""
    soma = sum(int(d) * (3 if i % 2 else 1) for i, d in enumerate(base12))
    return base12 + str((10 - soma % 10) % 10)


def criar(destino: Path) -> Path:
    rnd = random.Random(SEMENTE)
    destino = Path(destino)
    destino.parent.mkdir(parents=True, exist_ok=True)
    if destino.exists():
        destino.unlink()

    con = sqlite3.connect(destino)
    try:
        _popular(con, rnd)
        con.commit()
    finally:
        con.close()
    return destino


def _popular(con, rnd):
    con.executescript(ESQUEMA)
    con.execute("INSERT INTO empresa (nome, cidade, uf) VALUES (?, ?, ?)", EMPRESA)
    con.executemany(
        "INSERT INTO clientes (codigo, nome, setor, grupo, cidade, uf, copias_etiqueta) VALUES (?, ?, ?, ?, ?, ?, ?)",
        CLIENTES,
    )
    con.executemany(
        "INSERT INTO caixas (codigo, descricao, comprimento_cm, largura_cm, altura_cm, peso_max_kg) VALUES (?, ?, ?, ?, ?, ?)",
        CAIXAS,
    )

    # Produtos: moda tem grade (cor x tamanho); os outros setores controlam lote.
    seq_ean = 0
    produtos_por_setor = {s: [] for s in CATALOGO}
    prefixo_ref = {"moda": "MD", "autopecas": "AP", "alimentos": "AL", "cosmeticos": "CS"}
    for setor, itens in CATALOGO.items():
        for n, (descricao, unidade, peso) in enumerate(itens, start=1):
            referencia = f"{prefixo_ref[setor]}{n:03d}"
            if setor == "moda":
                grade = [(c, t) for c in rnd.sample(CORES, 3) for t in TAMANHOS]
            else:
                grade = [(None, None)]
            for cor, tamanho in grade:
                seq_ean += 1
                ean = ean13(f"20{seq_ean:010d}")
                cur = con.execute(
                    "INSERT INTO produtos (referencia, descricao, setor, cor, tamanho, ean, unidade, peso_kg, controla_lote)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (referencia, descricao, setor, cor, tamanho, ean, unidade, peso, 0 if setor == "moda" else 1),
                )
                produtos_por_setor[setor].append(cur.lastrowid)

    # Estoque: moda em um lote só; os outros em 1 a 3 lotes com validade.
    for setor, ids in produtos_por_setor.items():
        for pid in ids:
            lotes = 1 if setor == "moda" else rnd.randint(1, 3)
            for k in range(lotes):
                lote = f"L{HOJE.year % 100:02d}{rnd.randint(1, 52):02d}{k + 1}"
                validade = None
                if setor in ("alimentos", "cosmeticos"):
                    validade = (HOJE + timedelta(days=rnd.randint(60, 540))).isoformat()
                endereco = f"{rnd.choice('ABCD')}{rnd.randint(1, 20):02d}-{rnd.randint(1, 5)}"
                con.execute(
                    "INSERT INTO estoque (produto_id, lote, validade, endereco, quantidade) VALUES (?, ?, ?, ?, ?)",
                    (pid, lote, validade, endereco, rnd.randint(0, 400)),
                )

    # Pedidos: 10 por cliente, com 2 a 8 itens.
    numero = 100000
    status_possiveis = ["aberto"] * 5 + ["separacao"] * 3 + ["expedido"] * 2
    for cid, (codigo, _nome, setor, *_resto) in enumerate(CLIENTES, start=1):
        sigla = codigo[:2].upper()
        for k in range(1, 11):
            numero += 1
            emissao = HOJE - timedelta(days=rnd.randint(0, 20))
            status = rnd.choice(status_possiveis)
            cur = con.execute(
                "INSERT INTO pedidos (numero, cliente_id, pedido_cliente, emissao, previsao, status) VALUES (?, ?, ?, ?, ?, ?)",
                (str(numero), cid, f"{sigla}-{HOJE.year}-{k:04d}", emissao.isoformat(),
                 (emissao + timedelta(days=rnd.randint(3, 10))).isoformat(), status),
            )
            pedido_id = cur.lastrowid
            opcoes = produtos_por_setor[setor]
            for pid in rnd.sample(opcoes, min(len(opcoes), rnd.randint(2, 8))):
                qtd = rnd.choice([6, 12, 12, 24, 36, 48]) if setor == "moda" else rnd.randint(1, 60)
                entregue = qtd if status == "expedido" else 0
                con.execute(
                    "INSERT INTO pedido_itens (pedido_id, produto_id, quantidade, quantidade_entregue) VALUES (?, ?, ?, ?)",
                    (pedido_id, pid, qtd, entregue),
                )


if __name__ == "__main__":
    alvo = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).with_name("spool_demo.sqlite")
    print(f"Banco de demonstração gravado em {criar(alvo)}")
