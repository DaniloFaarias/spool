"""Testes do banco de demonstração e das consultas. Rodar: python -m unittest -v"""
import re
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "demo"))
import gerar_demo  # noqa: E402

CONSULTAS = RAIZ / "demo" / "consultas"


def ler_consulta(nome: str) -> str:
    texto = (CONSULTAS / f"{nome}.sql").read_text(encoding="utf-8")
    return "\n".join(l.split("--", 1)[0] for l in texto.splitlines()).strip()


def executar(con, nome: str, *params):
    """Expande ? e ?* do mesmo jeito que o núcleo do Spool (um valor; lista de valores como texto)."""
    sql, binds, fila = ler_consulta(nome), [], list(params)

    def troca(m):
        v = fila.pop(0)
        if m.group(0) == "?*":
            binds.extend(str(x) for x in v)
            return ",".join(["CAST(? AS VARCHAR(100))"] * len(v))
        binds.append(v)
        return "?"

    sql = re.sub(r"\?\*|\?", troca, sql)
    cur = con.execute(sql, binds)
    colunas = [d[0] for d in cur.description]
    return [dict(zip(colunas, linha)) for linha in cur.fetchall()]


class _Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.arq = gerar_demo.criar(Path(cls.tmp.name) / "demo.sqlite")
        cls.con = sqlite3.connect(f"file:{cls.arq}?mode=ro", uri=True)

    @classmethod
    def tearDownClass(cls):
        cls.con.close()
        cls.tmp.cleanup()

    def um(self, sql):
        return self.con.execute(sql).fetchone()[0]


class BancoDemo(_Base):
    def test_quantidades(self):
        self.assertEqual(self.um("SELECT COUNT(*) FROM clientes"), 4)
        self.assertEqual(self.um("SELECT COUNT(*) FROM pedidos"), 40)
        self.assertGreater(self.um("SELECT COUNT(*) FROM produtos"), 50)
        self.assertEqual(self.um("SELECT COUNT(*) FROM pedido_itens WHERE quantidade <= 0"), 0)

    def test_ean_valido_e_de_uso_interno(self):
        for (ean,) in self.con.execute("SELECT ean FROM produtos"):
            self.assertRegex(ean, r"^2\d{12}$")
            self.assertEqual(gerar_demo.ean13(ean[:12]), ean)

    def test_moda_tem_grade_e_os_outros_lote(self):
        self.assertEqual(self.um("SELECT COUNT(*) FROM produtos WHERE setor='moda' AND (cor IS NULL OR tamanho IS NULL)"), 0)
        self.assertEqual(self.um("SELECT COUNT(*) FROM produtos WHERE setor<>'moda' AND controla_lote<>1"), 0)

    def test_pedido_so_tem_produto_do_setor_do_cliente(self):
        self.assertEqual(self.um(
            "SELECT COUNT(*) FROM pedido_itens i JOIN pedidos p ON p.id=i.pedido_id "
            "JOIN clientes c ON c.id=p.cliente_id JOIN produtos pr ON pr.id=i.produto_id "
            "WHERE pr.setor<>c.setor"), 0)

    def test_repetivel(self):
        with tempfile.TemporaryDirectory() as d:
            outro = sqlite3.connect(gerar_demo.criar(Path(d) / "b.sqlite"))
            try:
                self.assertEqual(list(self.con.iterdump()), list(outro.iterdump()))
            finally:
                outro.close()

    def test_banco_aberto_so_leitura_recusa_escrita(self):
        with self.assertRaises(sqlite3.OperationalError):
            self.con.execute("DELETE FROM pedidos")


class Consultas(_Base):
    def test_cliente_pedido_roteia_cada_pedido(self):
        r = executar(self.con, "hub/cliente_pedido", ["100001", "100040", "999999"])
        self.assertEqual({x["PEDIDO"]: x["MODULO"] for x in r}, {"100001": "atena", "100040": "selene"})

    def test_pedido_itens(self):
        r = executar(self.con, "comum/pedido_itens", ["100001"])
        self.assertTrue(r)
        self.assertTrue(all(x["CLIENTE"] == "Atena Têxtil" and x["TAMANHO"] for x in r))

    def test_entrega_carteira(self):
        r = executar(self.con, "comum/entrega_carteira", ["100011", "100012"])
        self.assertEqual(len(r), 2)

    def test_estoque(self):
        total = executar(self.con, "comum/estoque_referencia", ["AP001", "AL001"])
        lotes = executar(self.con, "comum/estoque_lote", ["AP001", "AL001"])
        self.assertEqual(len(total), 2)
        for t in total:
            self.assertEqual(t["QTDE_TOTAL"], sum(l["QTDE"] for l in lotes if l["REFERENCIA"] == t["REFERENCIA"]))

    def test_lista_separacao_em_ordem_de_endereco(self):
        aberto = self.um("SELECT numero FROM pedidos WHERE status='aberto' ORDER BY numero LIMIT 1")
        r = executar(self.con, "comum/lista_separacao", aberto)
        self.assertTrue(r)
        self.assertEqual([x["ENDERECO"] for x in r], sorted(x["ENDERECO"] for x in r))

    def test_consultas_sao_so_leitura_e_declaram_modulos(self):
        proibido = re.compile(r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|ATTACH|PRAGMA)\b", re.I)
        for arq in CONSULTAS.rglob("*.sql"):
            nome = f"{arq.parent.name}/{arq.stem}"
            sql = ler_consulta(nome)
            self.assertRegex(sql, r"^(SELECT|WITH)\b", nome)
            self.assertIsNone(proibido.search(sql), nome)
            if arq.parent.name == "comum":
                self.assertRegex(arq.read_text(encoding="utf-8"), r"--\s*modulos\s*:", nome)


if __name__ == "__main__":
    unittest.main()
