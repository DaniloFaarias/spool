"""Testes do romaneio (HTML e PDF) e dos módulos de exemplo. Rodar: python -m unittest discover -s tests -t ."""
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

RAIZ = Path(__file__).resolve().parent.parent
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

from spool import pdf, planilha  # noqa: E402
from spool.nucleo.expedicao import Expedicao  # noqa: E402
from spool.nucleo.layout import validar_layout  # noqa: E402
from spool.nucleo.modulos import Modulos  # noqa: E402

PASTA_MODULOS = RAIZ / "modulos"
TEM_MOTOR = (RAIZ / "spool" / "zpl" / "motor.py").exists()
RE_NOME = re.compile(r"^romaneio-900001-\d{8}-\d{6}(-\d+)?\.(pdf|html)$")


def pedido_grade():
    exp = Expedicao(None, Modulos(PASTA_MODULOS), None, None, None, motor=object())
    return exp.processar_linhas("atena", planilha.ler(RAIZ / "demo" / "pedido_exemplo.csv"))


def pedido_itens():
    return {"pedido": "900001", "pedido_cliente": "HF-<9>", "cliente": "Hefesto <Autopeças> & Cia",
            "modulo": "hefesto", "tamanhos": [], "total_pecas": 27,
            "volumes": [{"vol": 1, "total_vol": 2, "pedido": "900001", "total": 20,
                         "grade": [{"cor": "", "fim": "", "referencia": "AP001", "descricao": "Pastilha",
                                    "ean": "2000000000600", "unidade": "JG", "tams": {}, "tt": 20}],
                         "extra": {"referencia": "AP001", "descricao": "Pastilha"}},
                        {"vol": 2, "total_vol": 2, "pedido": "900001", "total": 7,
                         "grade": [{"cor": "", "fim": "", "referencia": "AP002", "descricao": "Filtro",
                                    "ean": "", "unidade": "", "tams": {}, "tt": 7}],
                         "extra": {"referencia": "AP002", "descricao": "Filtro"}}],
            "itens": [], "bloqueios": [], "avisos": []}


class TestRomaneio(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.pasta = Path(self._tmp.name) / "saida"

    def tearDown(self):
        self._tmp.cleanup()

    def test_conteudo(self):
        d = pdf.conteudo(pedido_grade(), "Argo Logística")
        self.assertEqual(d["total_pecas"], 114)
        self.assertEqual(d["total_volumes"], len(d["linhas"]))
        self.assertEqual(sum(l["qtd"] for l in d["linhas"]), 114)
        primeiro = d["linhas"][0]
        self.assertEqual(primeiro["referencia"], "MD001")
        self.assertTrue(any(x.startswith("PRETO: P ") for x in primeiro["detalhes"]), primeiro["detalhes"])

    def test_html_sem_reportlab(self):
        with mock.patch("spool.pdf.tem_reportlab", return_value=False):
            arq = pdf.romaneio(pedido_grade(), self.pasta, empresa="Argo Logística")
        self.assertEqual(arq.suffix, ".html")
        self.assertRegex(arq.name, RE_NOME)
        t = arq.read_text(encoding="utf-8")
        for trecho in ("<!DOCTYPE html>", "@media print", "@page", "Argo Logística", "Atena Têxtil",
                       "900001", "AT-2026-9001", "MD001", "Camiseta básica algodão", "PRETO: P 12",
                       "Total de peças", ">114<", "Conferente", "Assinatura"):
            self.assertIn(trecho, t)

    def test_html_itens_escapa(self):
        with mock.patch("spool.pdf.tem_reportlab", return_value=False):
            arq = pdf.romaneio(pedido_itens(), self.pasta)
        t = arq.read_text(encoding="utf-8")
        self.assertIn("Hefesto &lt;Autopeças&gt; &amp; Cia", t)
        self.assertNotIn("<Autopeças>", t)
        self.assertIn("AP001 — Pastilha · EAN 2000000000600 · 20 JG", t)
        self.assertIn("AP002 — Filtro · 7 UN", t)
        self.assertIn("Romaneio de expedição", t)         # sem empresa

    def test_nao_sobrescreve(self):
        with mock.patch("spool.pdf.tem_reportlab", return_value=False):
            arqs = [pdf.romaneio(pedido_itens(), self.pasta) for _ in range(3)]
        self.assertEqual(len({a.name for a in arqs}), 3)
        self.assertTrue(all(a.stat().st_size > 0 for a in arqs))

    def test_pedido_invalido(self):
        with self.assertRaises(ValueError):
            pdf.romaneio({"volumes": []}, self.pasta)

    def test_tem_reportlab(self):
        self.assertIsInstance(pdf.tem_reportlab(), bool)

    @unittest.skipUnless(pdf.tem_reportlab(), "reportlab não instalado")
    def test_pdf(self):
        for p in (pedido_grade(), pedido_itens()):
            arq = pdf.romaneio(p, self.pasta, empresa="Argo Logística")
            self.assertEqual(arq.suffix, ".pdf")
            self.assertRegex(arq.name, RE_NOME)
            dados = arq.read_bytes()
            self.assertTrue(dados.startswith(b"%PDF"))
            self.assertIn(b"%%EOF", dados[-64:])


class TestModulosExemplo(unittest.TestCase):
    def test_quatro_carregam(self):
        m = Modulos(PASTA_MODULOS)
        ids = {x["id"] for x in m.listar()}
        self.assertTrue({"atena", "hefesto", "demeter", "selene"} <= ids)
        self.assertEqual(m.erros, {})
        self.assertEqual(m.obter("demeter").meta["volumes"]["modo"], "itens")
        self.assertTrue(m.obter("demeter").bloqueia("sem_saldo"))
        self.assertEqual(m.obter("selene").meta["volumes"]["modo"], "unico")
        self.assertEqual(m.modulo_do_cliente("Deméter Alimentos"), "demeter")
        self.assertEqual(m.modulo_do_cliente("Selene Cosméticos"), "selene")
        cores = {m.obter(i).meta["accent"] for i in ("atena", "hefesto", "demeter", "selene")}
        self.assertEqual(len(cores), 4)

    def test_layouts_validos(self):
        for mid in ("demeter", "selene"):
            bruto = json.loads((PASTA_MODULOS / mid / "layout.json").read_text(encoding="utf-8"))
            lay = validar_layout(bruto)
            self.assertEqual(len(lay["elementos"]), len(bruto["elementos"]), mid)
        selene = validar_layout(json.loads((PASTA_MODULOS / "selene" / "layout.json").read_text(encoding="utf-8")))
        self.assertEqual((selene["largura"], selene["altura"]), (800, 400))
        self.assertTrue(any(e["tipo"] == "qrcode" and e["campo"] == "pedido" for e in selene["elementos"]))

    @unittest.skipUnless(TEM_MOTOR, "spool.zpl.motor ainda não existe")
    def test_zpl_motor_real(self):
        from spool.zpl import motor
        m = Modulos(PASTA_MODULOS)
        exp = Expedicao(None, m, None, None, None, motor=motor)
        for mid in ("demeter", "selene"):
            mod = m.obter(mid)
            lay = validar_layout(json.loads((mod.pasta / "layout.json").read_text(encoding="utf-8")),
                                 simbologias=tuple(motor.SIMBOLOGIAS))
            pedido, volume = exp.amostra(mod.meta)
            z = motor.zpl_etiqueta(lay, exp.campos(mod, volume, pedido), volume, pedido["tamanhos"], mod.meta["zpl"])
            self.assertTrue(z.startswith("^XA"), mid)
            self.assertTrue(z.rstrip().endswith("^XZ"), mid)
            if mid == "demeter":
                self.assertIn("L2612A", z)
                self.assertIn("30/06/2027", z)
            else:
                self.assertIn("^PW800", z)
                self.assertIn("^LL400", z)
                self.assertIn("^BQN", z)
                self.assertIn("A,000000", z)          # QR com o número do pedido


if __name__ == "__main__":
    unittest.main()
