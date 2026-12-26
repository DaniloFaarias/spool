"""Testes de spool.seguranca e spool.banco. Rodar: python -m unittest discover -s tests -t ."""
import logging
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "demo"))
import gerar_demo  # noqa: E402

from spool.banco import Banco, SQLiteDriver, linhas_dict  # noqa: E402
from spool.seguranca import MAX_PARAMS, TIMEOUT_MAX, ler_consulta, montar_sql  # noqa: E402

CONSULTAS = RAIZ / "demo" / "consultas"
logging.getLogger("spool").addHandler(logging.NullHandler())   # avisos esperados não poluem a saída


class LerConsulta(unittest.TestCase):
    def test_valida_cabecalhos(self):
        q = ler_consulta("comum/x", "-- modulos: Atena, hefesto\n-- timeout: 999\nSELECT 1;\n")
        self.assertEqual(q["modulos"], ["atena", "hefesto"])
        self.assertEqual(q["timeout"], TIMEOUT_MAX)
        self.assertEqual(q["sql"], "SELECT 1")

    def test_with_aceito(self):
        ler_consulta("atena/x", "WITH a AS (SELECT 1 AS n) SELECT n FROM a")

    def test_so_select_ou_with(self):
        with self.assertRaises(ValueError):
            ler_consulta("atena/x", "DELETE FROM pedidos")
        with self.assertRaises(ValueError):
            ler_consulta("atena/x", "-- SELECT\nVALUES (1)")

    def test_ponto_e_virgula_recusado(self):
        with self.assertRaises(ValueError):
            ler_consulta("atena/x", "SELECT 1; SELECT 2")

    def test_palavras_proibidas(self):
        for palavra in ("INSERT INTO t VALUES (1)", "UPDATE t", "delete", "DROP TABLE t", "ALTER", "CREATE",
                        "exec sp_who", "xp_cmdshell", "INTO t", "SET x", "ATTACH 'a' AS b", "DETACH b",
                        "PRAGMA query_only", "pragma_table_info('t')", "VACUUM", "REPLACE",
                        "load_extension('x')", "WAITFOR"):
            with self.subTest(palavra=palavra):
                with self.assertRaises(ValueError):
                    ler_consulta("atena/x", f"SELECT * FROM t WHERE {palavra}")

    def test_comentario_nao_esconde_nada(self):
        q = ler_consulta("atena/x", "SELECT 1 /* DROP TABLE t */ -- DELETE\n")
        self.assertEqual(q["sql"], "SELECT 1")
        with self.assertRaises(ValueError):
            ler_consulta("atena/x", "SELECT 1 /* x */ ; DROP TABLE t")

    def test_nome(self):
        for nome in ("Atena/x", "x", "a/b/c", "a/b.sql", "", None):
            with self.subTest(nome=nome):
                with self.assertRaises(ValueError):
                    ler_consulta(nome, "SELECT 1")

    def test_comum_exige_modulos(self):
        with self.assertRaises(ValueError):
            ler_consulta("comum/x", "SELECT 1")


class MontarSql(unittest.TestCase):
    def test_expande_lista(self):
        sql, binds = montar_sql("SELECT * FROM t WHERE a = ? AND b IN (?*)", ("x", [1, "2", 3]))
        self.assertEqual(sql, "SELECT * FROM t WHERE a = ? AND b IN "
                              "(CAST(? AS VARCHAR(100)),CAST(? AS VARCHAR(100)),CAST(? AS VARCHAR(100)))")
        self.assertEqual(binds, ["x", "1", "2", "3"])

    def test_faltam_e_sobram(self):
        with self.assertRaises(ValueError):
            montar_sql("SELECT ? , ?", ("a",))
        with self.assertRaises(ValueError):
            montar_sql("SELECT ?", ("a", "b"))

    def test_tipos_errados(self):
        for sql, params in (("SELECT ?", ([1],)), ("SELECT ?", (None,)), ("SELECT (?*)", ("a",)),
                            ("SELECT (?*)", ([],)), ("SELECT (?*)", ([None],)), ("SELECT (?*)", ([[1]],))):
            with self.subTest(sql=sql, params=params):
                with self.assertRaises(ValueError):
                    montar_sql(sql, params)

    def test_limite_de_parametros(self):
        montar_sql("SELECT (?*)", (list(range(MAX_PARAMS)),))
        with self.assertRaises(ValueError):
            montar_sql("SELECT (?*)", (list(range(MAX_PARAMS + 1)),))


class _ComBanco(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.arq = gerar_demo.criar(Path(cls.tmp.name) / "demo.sqlite")
        cls.driver = SQLiteDriver(cls.arq)
        cls.banco = Banco(CONSULTAS, cls.driver)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()


class BancoDemo(_ComBanco):
    def test_carrega_as_consultas(self):
        nomes = self.banco.nomes()
        self.assertIn("comum/pedido_itens", nomes)
        self.assertIn("hub/cliente_pedido", nomes)
        self.assertEqual(len(nomes), len(list(CONSULTAS.rglob("*.sql"))))

    def test_pedido_itens_para_atena(self):
        r = self.banco.consultar("atena", "comum/pedido_itens", (["100001"],))
        self.assertIn("CLIENTE", r["colunas"])
        linhas = linhas_dict(r)
        self.assertTrue(linhas)
        self.assertTrue(all(x["PEDIDO"] == "100001" and x["CLIENTE"] == "Atena Têxtil" for x in linhas))

    def test_para_modulo(self):
        consultar = self.banco.para_modulo("atena")
        r = consultar("comum/lista_separacao", "100001")
        self.assertIsInstance(r["linhas"], list)
        with self.assertRaises(PermissionError):
            consultar("hub/cliente_pedido", ["100001"])

    def test_modulo_fora_da_lista(self):
        self.assertTrue(self.banco.pode("atena", "comum/estoque_lote"))
        self.assertFalse(self.banco.pode("zeus", "comum/estoque_lote"))
        with self.assertRaises(PermissionError):
            self.banco.consultar("zeus", "comum/estoque_lote", (["AP001"],))
        with self.assertRaises(PermissionError):
            self.banco.consultar("intruso", "comum/pedido_itens", (["100001"],))
        with self.assertRaises(PermissionError):
            self.banco.consultar("atena", "comum/nao_existe")
        self.assertFalse(self.banco.pode("", "comum/pedido_itens"))

    def test_hub_so_para_o_nucleo(self):
        r = self.banco.consultar("@hub", "hub/cliente_pedido", (["100001", "100040"],))
        self.assertEqual({x["PEDIDO"]: x["MODULO"] for x in linhas_dict(r)}, {"100001": "atena", "100040": "selene"})
        for modulo in ("hub", "atena", "@outro", "@hub "):
            with self.subTest(modulo=modulo):
                self.assertFalse(self.banco.pode(modulo, "hub/cliente_pedido"))
        self.assertFalse(self.banco.pode("@hub", "comum/pedido_itens"))


class PastaPropria(unittest.TestCase):
    def test_pasta_do_modulo_e_consulta_invalida_ignorada(self):
        with tempfile.TemporaryDirectory() as d:
            pasta = Path(d) / "consultas"
            (pasta / "atena").mkdir(parents=True)
            (pasta / "comum").mkdir()
            (pasta / "atena" / "boa.sql").write_text("SELECT 1 AS UM", encoding="utf-8")
            (pasta / "atena" / "ruim.sql").write_text("DELETE FROM pedidos", encoding="utf-8")
            (pasta / "comum" / "sem_modulos.sql").write_text("SELECT 1", encoding="utf-8")
            (pasta / "solta.sql").write_text("SELECT 1", encoding="utf-8")
            arq = gerar_demo.criar(Path(d) / "demo.sqlite")
            with self.assertLogs("spool", logging.WARNING) as logs:
                banco = Banco(pasta, SQLiteDriver(arq))
            self.assertEqual(banco.nomes(), ["atena/boa"])
            self.assertEqual(len(logs.records), 3)
            self.assertEqual(banco.consultar("atena", "atena/boa")["linhas"], [(1,)])
            self.assertFalse(banco.pode("hefesto", "atena/boa"))


class DriverSoLeitura(_ComBanco):
    def test_recusa_escrita_mesmo_sem_validacao(self):
        maliciosas = ["DELETE FROM pedidos", "UPDATE pedidos SET status='x'", "CREATE TABLE z (a)",
                      "INSERT INTO clientes (codigo) VALUES ('x')", "PRAGMA query_only=OFF",
                      f"ATTACH DATABASE '{Path(self.tmp.name).as_posix()}/novo.db' AS n",
                      "SELECT load_extension('x')"]
        for sql in maliciosas:
            with self.subTest(sql=sql):
                with self.assertRaises(sqlite3.DatabaseError):
                    self.driver.executar(sql, [], 5)
        self.assertFalse((Path(self.tmp.name) / "novo.db").exists())
        self.assertEqual(self.driver.executar("SELECT COUNT(*) FROM pedidos", [], 5)[1], [(40,)])

    def test_le_normalmente(self):
        colunas, linhas = self.driver.executar("SELECT numero FROM pedidos WHERE numero = ?", ["100001"], 5)
        self.assertEqual((colunas, linhas), (["numero"], [("100001",)]))

    def test_arquivo_inexistente_nao_e_criado(self):
        falso = Path(self.tmp.name) / "nao_existe.sqlite"
        with self.assertRaises(FileNotFoundError):
            SQLiteDriver(falso).executar("SELECT 1", [], 5)
        self.assertFalse(falso.exists())


if __name__ == "__main__":
    unittest.main()
