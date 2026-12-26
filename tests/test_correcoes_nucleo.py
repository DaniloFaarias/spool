"""Correções da revisão: grade com muitos tamanhos, histórico (corrompido, trava, nomes) e imprimir(pedido)."""
import gzip
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

from spool.nucleo.expedicao import Expedicao  # noqa: E402
from spool.nucleo.historico import Historico, nome_arquivo  # noqa: E402
from spool.nucleo.layout import Layouts  # noqa: E402
from spool.nucleo.modulos import Modulos  # noqa: E402
from tests.test_nucleo import (BancoFalso, ImpressoraFalsa, MotorFalso, DONOS, PASTA_MODULOS, TEM_MOTOR,  # noqa: E402
                               _pedido, item)

CAMISETA = ["PP", "P", "M", "G", "GG"]
CALCA = ["36", "38", "40", "42", "44", "46"]


class MotorLimite(MotorFalso):
    """Como o motor real: mais de 10 tamanhos na tabela → ValueError."""

    def zpl_etiqueta(self, layout, campos, volume=None, tamanhos=None, opcoes=None):
        if volume and volume.get("grade") and len(tamanhos or []) > 10:
            raise ValueError(f"Quantidade de tamanhos não suportada na etiqueta: {len(tamanhos)}.")
        return super().zpl_etiqueta(layout, campos, volume, tamanhos, opcoes)


class _Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dados = Path(self._tmp.name) / "dados"
        self.modulos = Modulos(PASTA_MODULOS)
        self.layouts = Layouts(self.dados, self.modulos)
        self.hist = Historico(self.dados)

    def tearDown(self):
        self._tmp.cleanup()

    def _exp(self, itens, motor=None):
        self.imp = ImpressoraFalsa()
        self.banco = BancoFalso(DONOS + [("300001", "atena", "Atena Têxtil", "AT-3", "aberto")], itens)
        return Expedicao(self.banco, self.modulos, self.layouts, self.hist, self.imp, motor=motor or MotorLimite())


# ── 1. grade com mais de 10 tamanhos ─────────────────────────────────────
class TestGradeMuitosTamanhos(_Base):
    ITENS = ([item("300001", "CAM01", "PRETO", t, 2) for t in CAMISETA]
             + [item("300001", "CAL01", "AZUL", t, 2) for t in CALCA])

    def test_cada_volume_leva_os_tamanhos_da_referencia(self):
        exp = self._exp(self.ITENS)
        p = exp.processar("atena", "300001")
        self.assertEqual(p["bloqueios"], [])
        self.assertEqual(len(p["tamanhos"]), 11)                  # o pedido continua com todos
        por_ref = {v["extra"]["referencia"]: v["extra"]["tamanhos"] for v in p["volumes"]}
        self.assertEqual(por_ref, {"CAM01": CAMISETA, "CAL01": CALCA})
        r = exp.imprimir("atena")
        self.assertTrue(r["ok"], r)

    @unittest.skipUnless(TEM_MOTOR, "spool.zpl.motor ainda não existe")
    def test_motor_real(self):
        from spool.zpl import motor
        exp = self._exp(self.ITENS, motor)
        exp.processar("atena", "300001")
        r = exp.imprimir("atena")
        self.assertTrue(r["ok"], r)

    def test_referencia_com_tamanhos_demais_bloqueia_no_processamento(self):
        tams = CAMISETA + CALCA                                     # 11 tamanhos numa referência só
        exp = self._exp([item("300001", "KIT01", "PRETO", t, 1) for t in tams])
        p = exp.processar("atena", "300001")
        self.assertTrue(any("KIT01" in b and "11" in b for b in p["bloqueios"]), p["bloqueios"])
        self.assertFalse(exp.imprimir("atena")["ok"])
        self.assertEqual(self.imp.enviados, [])


# ── 2. histórico corrompido não apaga o .bak bom ─────────────────────────
class TestHistoricoCorrompido(_Base):
    def _arq(self, ped="100001"):
        return self.dados / "historico" / "atena" / nome_arquivo(ped)

    def test_principal_ilegivel_recupera_do_bak(self):
        self.hist.registrar("atena", "impressao", _pedido(1))
        self.hist.registrar("atena", "impressao", _pedido(2))      # .bak = versão 1
        arq = self._arq()
        arq.write_bytes(b"lixo")
        doc = self.hist.carregar("atena", "100001")                # carregar recorre ao .bak
        self.assertEqual(len(doc["versoes"]), 1)
        self.hist.registrar("atena", "impressao", _pedido(3))
        doc = self.hist.carregar("atena", "100001")
        self.assertEqual([v["total_volumes"] for v in doc["versoes"]], [1, 3])   # não recomeçou vazio
        self.assertTrue(arq.with_name(arq.name + ".corrompido").exists())
        with gzip.open(arq.with_name(arq.name + ".bak"), "rt", encoding="utf-8") as f:
            json.load(f)                                           # o .bak continua legível

    def test_nunca_copia_ilegivel_sobre_o_bak(self):
        self.hist.registrar("atena", "impressao", _pedido(1))
        self.hist.registrar("atena", "impressao", _pedido(2))
        arq = self._arq()
        bak = arq.with_name(arq.name + ".bak")
        arq.write_bytes(b"lixo")
        bak.write_bytes(b"lixo tambem")                            # os dois ruins: recomeça
        self.hist.registrar("atena", "impressao", _pedido(4))
        self.assertEqual(len(self.hist.carregar("atena", "100001")["versoes"]), 1)
        # agora o principal é bom; corromper de novo e gravar não pode estragar o .bak
        self.hist.registrar("atena", "impressao", _pedido(5))      # .bak = versão com 4 volumes
        arq.write_bytes(b"lixo")
        self.hist.registrar("atena", "impressao", _pedido(6))
        with gzip.open(bak, "rt", encoding="utf-8") as f:
            self.assertIsInstance(json.load(f), dict)
        self.assertEqual([v["total_volumes"] for v in self.hist.carregar("atena", "100001")["versoes"]], [4, 6])


# ── 3. gravação concorrente ──────────────────────────────────────────────
class TestHistoricoConcorrente(_Base):
    def test_vinte_threads_no_mesmo_pedido(self):
        erros = []

        def um():
            try:
                self.hist.registrar("atena", "impressao", _pedido(1))
            except Exception as e:                                  # noqa: BLE001
                erros.append(e)

        ts = [threading.Thread(target=um) for _ in range(20)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.assertEqual(erros, [])
        doc = self.hist.carregar("atena", "100001")
        self.assertEqual(sum(len(v["eventos"]) for v in doc["versoes"]), 20)
        self.assertEqual(list((self.dados / "historico" / "atena").glob("*.tmp")), [])

    def test_modelos_vinte_threads(self):
        from spool.modelos import ModelosHub
        hub = ModelosHub(Path(self._tmp.name) / "modelos", enviar=lambda z: "teste")
        self.assertTrue(hub.criar("Caixa", "branco", campos=["codigo"])["ok"])
        erros = []

        def um():
            try:
                r = hub.imprimir("@caixa", [{"codigo": "1"}])
                if not r["ok"]:
                    erros.append(r)
                r = hub.chamar("@caixa", "salvar_layout", {"layout": hub.chamar("@caixa", "carregar_layout", {})["layout"]})
                if not r.get("ok"):
                    erros.append(r)
            except Exception as e:                                  # noqa: BLE001
                erros.append(e)

        ts = [threading.Thread(target=um) for _ in range(20)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.assertEqual(erros, [])
        self.assertEqual(len(hub._hist("@caixa")), 20)
        self.assertEqual(list(hub.pasta.rglob("*.tmp")), [])


# ── 4. pedidos diferentes em arquivos diferentes ─────────────────────────
class TestNomesDeArquivo(_Base):
    def test_sem_colisao(self):
        pares = [("123/1", "123_1"), ("ab-1", "AB-1"), ("x.1", "x_1")]
        for a, b in pares:
            self.assertNotEqual(nome_arquivo(a).lower(), nome_arquivo(b).lower())
            self.hist.registrar("atena", "impressao", _pedido(1, a))
            self.hist.registrar("atena", "impressao", _pedido(2, b))
            self.assertEqual(self.hist.carregar("atena", a)["pedido"], a)
            self.assertEqual(self.hist.carregar("atena", b)["pedido"], b)
            self.assertEqual(len(self.hist.carregar("atena", a)["versoes"]), 1)

    def test_confere_pedido_ao_abrir(self):
        self.hist.registrar("atena", "impressao", _pedido(1, "AAA1"))
        arq = self.dados / "historico" / "atena" / nome_arquivo("AAA1")
        arq.rename(arq.with_name(nome_arquivo("BBB1")))           # arquivo com outro pedido dentro
        with self.assertRaises(LookupError):
            self.hist.carregar("atena", "BBB1")

    def test_buscar_numerico_e_com_letras(self):
        self.hist.registrar("atena", "impressao", _pedido(1, "100001"))
        self.hist.registrar("atena", "impressao", _pedido(1, "AT-2026/77"))
        self.assertEqual([a["pedido"] for a in self.hist.buscar("1000")], ["100001"])
        self.assertEqual([a["pedido"] for a in self.hist.buscar("at-2026")], ["AT-2026/77"])
        self.assertEqual([a["pedido"] for a in self.hist.buscar("2026/77")], ["AT-2026/77"])

    def test_arquivo_no_nome_antigo_continua_valendo(self):
        pasta = self.dados / "historico" / "atena"
        pasta.mkdir(parents=True)
        doc = {"formato": 1, "modulo": "atena", "pedido": "100009", "pedido_cliente": "", "cliente": "",
               "versoes": [{"id": 1, "tamanhos": [], "total_volumes": 1, "total_pecas": 10,
                            "volumes": _pedido(1, "100009")["volumes"], "eventos": []}]}
        with gzip.open(pasta / "100009.json.gz", "wt", encoding="utf-8") as f:
            json.dump(doc, f)
        self.assertEqual(self.hist.carregar("atena", "100009")["pedido"], "100009")
        self.assertEqual([a["pedido"] for a in self.hist.buscar("10000")], ["100009"])
        self.hist.registrar("atena", "impressao", _pedido(1, "100009"))
        d = self.hist.carregar("atena", "100009")
        self.assertEqual((len(d["versoes"]), len(d["versoes"][0]["eventos"])), (1, 1))
        self.assertEqual([a.name for a in pasta.glob("*.json.gz")], [nome_arquivo("100009")])


# ── 5. imprimir o pedido certo ───────────────────────────────────────────
class TestImprimirPedidoCerto(_Base):
    def test_pedido_diferente_do_processado(self):
        exp = self._exp([item("100001", "MD001", "PRETO", "M", 5), item("100002", "MD003", "VERDE", "M", 6)])
        exp.processar("atena", "100001")
        exp.processar("atena", "100002")                            # a outra aba processou depois
        r = exp.imprimir("atena", pedido="100001")
        self.assertEqual(r, {"ok": False, "total": 0,
                             "erro": "O pedido 100001 não é o que está processado (100002). Processe de novo."})
        self.assertEqual(self.imp.enviados, [])
        self.assertTrue(exp.imprimir("atena", pedido="100002")["ok"])
        self.assertTrue(exp.imprimir("atena")["ok"])                # sem pedido: como antes

    def test_conferir_atual(self):
        exp = self._exp([item("100001", "MD001", "PRETO", "M", 5)])
        with self.assertRaises(ValueError):
            exp.conferir_atual("atena", "100001")                   # nada processado
        exp.processar("atena", "100001")
        self.assertEqual(exp.conferir_atual("atena", "100001")["pedido"], "100001")
        with self.assertRaises(ValueError) as cm:
            exp.conferir_atual("atena", "100002")
        self.assertIn("Processe de novo", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
