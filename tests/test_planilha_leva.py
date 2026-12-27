"""Planilha com vários pedidos, de vários clientes: cada um na fila do seu cliente, com ou sem banco."""
from __future__ import annotations

import unittest

from spool import planilha
from spool.app import SpoolAPI
from spool import config
from tests.test_app import RAIZ, BaseApp

CAB = "PEDIDO;PEDIDO_CLIENTE;CLIENTE;REFERENCIA;DESCRICAO;COR;TAMANHO;EAN;QUANTIDADE\n"
EXEMPLO = RAIZ / "demo" / "pedidos_do_dia.csv"


def linha(pedido, cliente, oc="OC-1", ref="R1", qtd="5"):
    return f"{pedido};{oc};{cliente};{ref};Item;PRETO;M;2000000000022;{qtd}\n"


class Base(BaseApp):
    def csv(self, *linhas, nome="p.csv"):
        arq = self.tmp / nome
        arq.write_text(CAB + "".join(linhas), encoding="utf-8")
        return arq

    def abrir(self, *linhas):
        r = self.chamar("exp_planilha", caminho=str(self.csv(*linhas)))
        self.assertTrue(r["ok"], r.get("erro"))
        return r

    @staticmethod
    def filas(r):
        return {g["modulo"]: [f["pedido"] for f in g["fila"]] for g in r["grupos"]}


class Leva(Base):
    def test_exemplo_da_demonstracao(self):
        r = self.chamar("exp_planilha", caminho=str(EXEMPLO))
        self.assertTrue(r["ok"], r.get("erro"))
        self.assertEqual(self.filas(r), {"atena": ["900101", "900103"], "hefesto": ["900102"], "demeter": ["900104"]})
        self.assertEqual((r["planilha"]["arquivo"], r["planilha"]["pedidos"]), ("pedidos_do_dia.csv", 4))
        for g in r["grupos"]:
            for f in g["fila"]:
                p = self.chamar("exp_processar", mid=g["modulo"], pedido=f["pedido"])
                self.assertTrue(p["ok"], p.get("erro"))
                self.assertEqual(p["pedido"]["bloqueios"], [])
                self.assertTrue(p["pedido"]["volumes"])
                self.assertTrue(self.chamar("exp_imprimir", mid=g["modulo"], pedido=f["pedido"])["ok"])

    def test_linhas_misturadas_ficam_no_pedido_certo(self):
        self.abrir(linha("1", "Atena Têxtil", ref="A"), linha("2", "HEFESTO AUTOPECAS LTDA", ref="B"),
                   linha("1", "ATENA TEXTIL", ref="C"))
        p = self.chamar("exp_processar", mid="atena", pedido="1")["pedido"]
        self.assertEqual([i["REFERENCIA"] for i in p["itens"]], ["A", "C"])
        self.assertEqual(p["bloqueios"], [])

    def test_digitar_pedido_acha_planilha_e_banco_juntos(self):
        self.abrir(linha("77", "Hefesto Autopeças"))
        r = self.chamar("exp_identificar", pedidos="77 100001 999999")
        self.assertEqual(self.filas(r), {"hefesto": ["77"], "atena": ["100001"]})
        self.assertEqual([g["fila"][0]["origem"] for g in r["grupos"]], ["planilha", "banco"])
        self.assertEqual(r["nao_encontrados"], ["999999"])
        r = self.chamar("exp_buscar", mid="atena", pedidos="77 100001")
        self.assertEqual([f["pedido"] for f in r["fila"]], ["100001"])
        self.assertEqual([f["modulo"] for f in r["fora"]], ["hefesto"])

    def test_planilha_vale_antes_do_banco_e_fechar_volta_ao_banco(self):
        self.abrir(linha("100001", "Atena Têxtil", ref="DA-PLANILHA"))
        p = self.chamar("exp_processar", mid="atena", pedido="100001")["pedido"]
        self.assertEqual([i["REFERENCIA"] for i in p["itens"]], ["DA-PLANILHA"])
        self.assertEqual(self.chamar("inicio")["planilha"]["pedidos"], 1)
        self.assertTrue(self.chamar("exp_planilha_fechar")["ok"])
        p = self.chamar("exp_processar", mid="atena", pedido="100001")["pedido"]
        self.assertNotIn("DA-PLANILHA", [i["REFERENCIA"] for i in p["itens"]])
        self.assertIsNone(self.chamar("inicio")["planilha"])

    def test_outra_planilha_troca_a_anterior(self):
        self.abrir(linha("77", "Atena Têxtil"))
        self.abrir(linha("78", "Atena Têxtil"))
        self.assertEqual(self.chamar("exp_identificar", pedidos="77")["nao_encontrados"], ["77"])

    def test_planilha_ruim_mantem_a_anterior(self):
        self.abrir(linha("77", "Atena Têxtil"))
        r = self.chamar("exp_planilha", caminho=str(self.csv(linha("", "Atena"), linha("5", "Atena"),
                                                             linha("6", "Atena"), nome="ruim.csv")))
        self.assertFalse(r["ok"])
        self.assertIn("sem número", r["erro"])
        self.assertIn("2", r["erro"])
        self.assertEqual(self.chamar("inicio")["planilha"]["arquivo"], "p.csv")

    def test_modulo_errado_bloqueia(self):
        self.abrir(linha("77", "Hefesto Autopeças"))
        p = self.chamar("exp_processar", mid="atena", pedido="77")["pedido"]
        self.assertTrue(any("outro cliente" in b for b in p["bloqueios"]), p["bloqueios"])
        self.assertFalse(self.chamar("exp_imprimir", mid="atena", pedido="77")["ok"])

    def test_dois_clientes_no_mesmo_pedido_bloqueia(self):
        self.abrir(linha("77", "Atena Têxtil"), linha("77", "Hefesto Autopeças"))
        p = self.chamar("exp_processar", mid="atena", pedido="77")["pedido"]
        self.assertTrue(any("mais de um cliente" in b for b in p["bloqueios"]), p["bloqueios"])

    def test_dois_pedidos_do_cliente_avisa(self):
        self.abrir(linha("77", "Atena Têxtil", oc="OC-1"), linha("77", "Atena Têxtil", oc="OC-2"))
        p = self.chamar("exp_processar", mid="atena", pedido="77")["pedido"]
        self.assertTrue(any("OC-2" in a for a in p["avisos"]), p["avisos"])

    def test_aviso_fica_so_no_pedido_da_linha(self):
        self.abrir(linha("1", "Atena Têxtil", qtd="1.200"), linha("2", "Atena Têxtil"))
        um = self.chamar("exp_processar", mid="atena", pedido="1")["pedido"]
        dois = self.chamar("exp_processar", mid="atena", pedido="2")["pedido"]
        self.assertTrue(any("1.200" in a for a in um["avisos"]))
        self.assertFalse(any("1.200" in a for a in dois["avisos"]))

    def test_cliente_desconhecido_ou_vazio_fica_para_escolher(self):
        r = self.abrir(linha("1", "Zeus Distribuidora"), linha("2", ""))
        self.assertEqual(r["grupos"], [])
        self.assertEqual([(x["pedido"], x["dono"]) for x in r["sem_modulo"]], [("1", ""), ("2", "")])
        p = self.chamar("exp_processar", mid="atena", pedido="1")["pedido"]
        self.assertEqual(p["bloqueios"], [])
        self.assertTrue(any("não reconhecido" in a for a in p["avisos"]))

    def test_numero_com_espaco_recusa(self):
        r = self.chamar("exp_planilha", caminho=str(self.csv(linha("AB 12", "Atena"))))
        self.assertFalse(r["ok"])
        self.assertIn("AB 12", r["erro"])

    def test_sem_numero_nenhum_recusa_e_um_so_pedido_aceita_vazio(self):
        with self.assertRaises(ValueError):
            planilha.ler_pedidos(self.csv(linha("", "Atena")))
        g = planilha.ler_pedidos(self.csv(linha("9", "Atena"), linha("", "Atena")))
        self.assertEqual([(x["pedido"], len(x["linhas"])) for x in g], [("9", 2)])

    def test_ajustar_e_reprocessar_pedido_da_planilha(self):
        self.abrir(linha("1", "Atena Têxtil", qtd="5"))
        self.chamar("exp_processar", mid="atena", pedido="1")
        r = self.chamar("exp_ajustar", mid="atena", pedido="1", base="entregar", itens={"0": 3})
        self.assertEqual(r["pedido"]["total_pecas"], 3)
        self.assertEqual(self.chamar("exp_processar", mid="atena", pedido="1")["pedido"]["total_pecas"], 5)


class SoPlanilha(Base):
    """[banco] tipo = "nenhum": nada da demonstração aparece."""

    def setUp(self):
        super().setUp()
        self.api.fechar()
        toml = self.tmp / "so.toml"
        toml.write_text((self.tmp / "spool.toml").read_text(encoding="utf-8").replace("[banco]\n", '[banco]\ntipo = "nenhum"\n'),
                        encoding="utf-8")
        self.api = SpoolAPI(config.carregar(toml), abrir_arquivos=False)

    def test_inicio_e_estoque(self):
        r = self.chamar("inicio")
        self.assertTrue(r["ok"] and r["sem_banco"])
        self.assertEqual(r["empresa"]["nome"], "")
        r = self.chamar("estoque", termo="AL001")
        self.assertFalse(r["ok"])
        self.assertIn("só com planilha", r["erro"])

    def test_pedido_da_demonstracao_nao_existe(self):
        r = self.chamar("exp_identificar", pedidos="100001")
        self.assertTrue(r["ok"], r.get("erro"))
        self.assertEqual(r["nao_encontrados"], ["100001"])

    def test_da_planilha_ate_a_etiqueta(self):
        self.abrir(linha("77", "Hefesto Autopeças"), linha("78", "Atena Têxtil"))
        self.assertEqual(self.filas(self.chamar("exp_identificar", pedidos="78 77 5")), {"atena": ["78"], "hefesto": ["77"]})
        self.assertEqual(self.chamar("exp_processar", mid="hefesto", pedido="77")["pedido"]["bloqueios"], [])
        self.assertTrue(self.chamar("exp_imprimir", mid="hefesto", pedido="77")["ok"])
        self.assertEqual(len(self.zpls()), 1)
        self.assertTrue(self.chamar("hist_reimprimir", mid="hefesto", pedido="77", volumes=[1])["ok"])
        self.assertFalse(self.chamar("exp_processar", mid="atena", pedido="100001")["ok"])


if __name__ == "__main__":
    unittest.main()
