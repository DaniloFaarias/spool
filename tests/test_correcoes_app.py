"""Testes das correções da revisão: token do modo navegador, pedido certo ao imprimir, trava,
erros esperados, caminho sem o usuário do Windows, id de elemento, ZPL grande e '1.200' na planilha.

Rodar: python -m unittest discover -s tests -t .
"""
import base64
import http.client
import json
import os
import re
import threading
import time
import unittest
import zlib
from pathlib import Path
from unittest import mock

from spool import planilha
from spool.app import caminho_tela, criar_servidor
from spool.nucleo.layout import validar_layout
from spool.zpl import importar as zimp
from tests.test_app import BaseApp


# ── layout: id de elemento ───────────────────────────────────────────────
class IdElemento(unittest.TestCase):
    def _lay(self, *ids):
        return {"versao": 3, "largura": 800, "altura": 560,
                "elementos": [{"id": i, "tipo": "caixa", "x": 0, "y": 0, "w": 10, "h": 10} for i in ids]}

    def test_id_valido_fica(self):
        lay = validar_layout(self._lay("moldura_1", "img-2"))
        self.assertEqual([e["id"] for e in lay["elementos"]], ["moldura_1", "img-2"])

    def test_id_invalido_vira_e_n(self):
        lay = validar_layout(self._lay("x');alert(1);('", "a" * 41, "D'AGUA", "ok"))
        ids = [e["id"] for e in lay["elementos"]]
        self.assertEqual(ids[:3], ["e1", "e2", "e3"])
        self.assertEqual(ids[3], "ok")

    def test_repetido_continua_valido(self):
        lay = validar_layout(self._lay("a" * 40, "a" * 40, "e1", "e1"))
        ids = [e["id"] for e in lay["elementos"]]
        self.assertEqual(len(set(ids)), 4)
        for i in ids:
            self.assertRegex(i, r"^[A-Za-z0-9_-]{1,40}$")

    def test_grupo_invalido_sai(self):
        lay = self._lay("a", "b")
        lay["elementos"][0]["grupo"] = "g1"
        lay["elementos"][1]["grupo"] = "g');x('"
        el = validar_layout(lay)["elementos"]
        self.assertEqual(el[0].get("grupo"), "g1")
        self.assertNotIn("grupo", el[1])


# ── importar ZPL: limites de memória ─────────────────────────────────────
class ZplGrande(unittest.TestCase):
    def test_dg_enorme_nao_aloca(self):
        zpl = "~DGR:A.GRF,100000000,10,FF\n^XA^FO10,10^XGR:A.GRF,1,1^FS^FO5,5^GB100,100,2^FS^XZ"
        t = time.perf_counter()
        r = zimp.importar(zpl)
        self.assertLess(time.perf_counter() - t, 2.0)
        if r["ok"]:
            self.assertFalse([e for e in r["layout"]["elementos"] if e["tipo"] == "imagem"])
            self.assertTrue(any("grande" in a for a in r["avisos"]), r["avisos"])
        else:
            self.assertIn("grande", r["erro"])

    def test_gf_enorme_nao_aloca(self):
        r = zimp.importar("^XA^FO10,10^GFA,100000000,100000000,10,FF^FS^FO5,5^GB100,100,2^FS^XZ")
        self.assertTrue(r["ok"], r.get("erro"))
        self.assertFalse([e for e in r["layout"]["elementos"] if e["tipo"] == "imagem"])
        self.assertTrue(any("grande" in a for a in r["avisos"]), r["avisos"])

    def test_z64_bomba_descomprime_so_o_necessario(self):
        b64 = base64.b64encode(zlib.compress(b"\xff" * 30_000_000, 9)).decode()
        with mock.patch.object(zlib, "decompress", side_effect=AssertionError("sem limite")):
            r = zimp.importar(f"^XA^FO10,10^GFA,800,800,10,:Z64:{b64}:0000^FS^XZ")
        self.assertTrue(r["ok"], r.get("erro"))
        img = [e for e in r["layout"]["elementos"] if e["tipo"] == "imagem"]
        self.assertEqual(len(img), 1)
        self.assertEqual(len(img[0]["hex"]), 1600)

    def test_imagem_normal_continua(self):
        r = zimp.importar("^XA^FO10,10^GFA,20,20,2,FFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF^FS^XZ")
        self.assertTrue(r["ok"], r.get("erro"))
        self.assertEqual(len([e for e in r["layout"]["elementos"] if e["tipo"] == "imagem"]), 1)


# ── planilha: '1.200' vira aviso ─────────────────────────────────────────
CSV_MILHAR = ("PEDIDO;CLIENTE;REFERENCIA;COR;TAMANHO;EAN;QUANTIDADE\n"
              "900001;Atena Têxtil;MD001;PRETO;M;2000000000022;1.200\n"
              "900001;Atena Têxtil;MD001;PRETO;G;2000000000039;12\n")


class PlanilhaMilhar(BaseApp):
    def _csv(self, texto=CSV_MILHAR):
        arq = self.tmp / "pedido.csv"
        arq.write_text(texto, encoding="utf-8")
        return arq

    def test_ler_com_avisos(self):
        linhas, avisos = planilha.ler_com_avisos(self._csv())
        self.assertEqual(linhas[0]["QUANTIDADE"], 1200)
        self.assertEqual(len(avisos), 1)
        self.assertIn("1.200", avisos[0])
        self.assertIn("Linha 2", avisos[0])

    def test_ler_guarda_ultimos_avisos(self):
        linhas = planilha.ler(self._csv())
        self.assertIsInstance(linhas, list)
        self.assertEqual(len(planilha.ultimos_avisos), 1)
        planilha.ler(self._csv(CSV_MILHAR.replace("1.200", "12")))
        self.assertEqual(planilha.ultimos_avisos, [])

    def test_app_mostra_aviso_com_o_pedido(self):
        r = self.chamar("exp_planilha", caminho=str(self._csv()))
        self.assertTrue(r["ok"], r.get("erro"))
        f = (r["grupos"] or [{"fila": r["sem_modulo"]}])[0]["fila"][0]
        r = self.chamar("exp_processar", mid="atena", pedido=f["pedido"])
        self.assertTrue(any("1.200" in a for a in r["pedido"]["avisos"]), r["pedido"]["avisos"])


# ── app: pedido certo, erros esperados, caminhos, trava ──────────────────
class PedidoCerto(BaseApp):
    def test_imprimir_pedido_diferente_recusa(self):
        self.chamar("exp_processar", mid="atena", pedido="100001")
        r = self.chamar("exp_imprimir", mid="atena", pedido="100002")
        self.assertFalse(r["ok"])
        self.assertIn("100002", r["erro"])
        self.assertEqual(self.zpls(), [])
        r = self.chamar("exp_imprimir", mid="atena", pedido="100001")
        self.assertTrue(r["ok"], r.get("erro"))

    def test_romaneio_pedido_diferente_recusa(self):
        self.chamar("exp_processar", mid="atena", pedido="100001")
        r = self.chamar("exp_romaneio", mid="atena", pedido="100002")
        self.assertFalse(r["ok"])
        self.assertIn("100002", r["erro"])

    def test_romaneio_sem_caminho_completo(self):
        self.chamar("exp_processar", mid="atena", pedido="100001")
        r = self.chamar("exp_romaneio", mid="atena", pedido="100001")
        self.assertTrue(r["ok"], r.get("erro"))
        self.assertNotIn(os.sep, r["arquivo"])
        self.assertNotIn("/", r["arquivo"])
        self.assertNotIn(str(self.tmp), r["msg"])
        self.assertNotIn(self.tmp.as_posix(), r["msg"])


class ErrosEsperados(BaseApp):
    def test_planilha_sem_openpyxl(self):
        arq = self.tmp / "p.xlsx"
        arq.write_bytes(b"PK")
        erro = RuntimeError("Para ler Excel instale o openpyxl (pip install openpyxl) ou salve a planilha como CSV.")
        with mock.patch.object(planilha, "ler_pedidos", side_effect=erro):
            r = self.chamar("exp_planilha", caminho=str(arq))
        self.assertFalse(r["ok"])
        self.assertNotIn("inesperado", r["erro"])
        self.assertIn("openpyxl", r["erro"])

    def test_impressora_runtime_e_oserror(self):
        self.chamar("exp_processar", mid="atena", pedido="100001")
        for erro in (RuntimeError("fila parada"), OSError(10061, "conexão recusada")):
            with mock.patch.object(self.api.expedicao, "imprimir", side_effect=erro):
                r = self.chamar("exp_imprimir", mid="atena", pedido="100001")
            self.assertFalse(r["ok"])
            self.assertNotIn("inesperado", r["erro"])
            with mock.patch.object(self.api.expedicao, "reimprimir", side_effect=erro):
                r = self.chamar("hist_reimprimir", mid="atena", pedido="100001")
            self.assertFalse(r["ok"])
            self.assertNotIn("inesperado", r["erro"])

    def test_pywintypes_error(self):
        erro_cls = type("error", (Exception,), {"__module__": "pywintypes"})
        self.chamar("exp_processar", mid="atena", pedido="100001")
        with mock.patch.object(self.api.expedicao, "imprimir",
                               side_effect=erro_cls(1801, "OpenPrinter", "O nome da impressora é inválido.")):
            r = self.chamar("exp_imprimir", mid="atena", pedido="100001")
        self.assertFalse(r["ok"])
        self.assertNotIn("inesperado", r["erro"])
        self.assertIn("impressora é inválido", r["erro"])


class CaminhoNaTela(BaseApp):
    def test_caminho_tela(self):
        with mock.patch.dict(os.environ, {"USERPROFILE": r"C:\Users\Fulano",
                                          "LOCALAPPDATA": r"C:\Users\Fulano\AppData\Local"}):
            if os.name == "nt":
                self.assertEqual(caminho_tela(r"C:\Users\Fulano\AppData\Local\Spool"), r"%LOCALAPPDATA%\Spool")
                self.assertEqual(caminho_tela(r"c:\users\fulano\Documentos\x"), r"%USERPROFILE%\Documentos\x")
                self.assertEqual(caminho_tela(r"C:\Users\Fulano2\x"), r"C:\Users\Fulano2\x")
            self.assertEqual(caminho_tela(r"D:\Spool\dados"), str(Path(r"D:\Spool\dados")))

    def test_inicio_sem_usuario(self):
        r = self.chamar("inicio")
        casa = os.path.expanduser("~")
        self.assertNotIn(casa.lower(), r["dados"].lower())
        self.assertEqual(r["dados"], caminho_tela(self.cfg.dados))


class Trava(BaseApp):
    def test_acoes_que_alteram_sao_serializadas(self):
        dentro, maximo, trava = [0], [0], threading.Lock()

        def lento(*a, **k):
            with trava:
                dentro[0] += 1
                maximo[0] = max(maximo[0], dentro[0])
            time.sleep(0.15)
            with trava:
                dentro[0] -= 1
            return {"ok": True, "msg": "ok", "total": 0}

        self.chamar("exp_processar", mid="atena", pedido="100001")
        with mock.patch.object(self.api.expedicao, "imprimir", side_effect=lento), \
                mock.patch.object(self.api.expedicao, "reimprimir", side_effect=lento), \
                mock.patch.object(self.api.layouts, "salvar", side_effect=lambda *a, **k: (lento(), {})[1]):
            ts = [threading.Thread(target=self.api.hub_call, args=(a, json.dumps(d))) for a, d in (
                ("exp_imprimir", {"mid": "atena"}), ("hist_reimprimir", {"mid": "atena", "pedido": "100001"}),
                ("lay_salvar", {"mid": "atena", "layout": {"elementos": []}}), ("exp_imprimir", {"mid": "atena"}))]
            for t in ts:
                t.start()
            for t in ts:
                t.join(10)
        self.assertEqual(maximo[0], 1)


# ── servidor: token e cabeçalhos ─────────────────────────────────────────
class ServidorSeguro(BaseApp):
    def setUp(self):
        super().setUp()
        self.srv = criar_servidor(self.api, 0)
        self.porta = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        super().tearDown()

    def _req(self, metodo, caminho, corpo=None, cab=None):
        c = http.client.HTTPConnection("127.0.0.1", self.porta, timeout=10)
        try:
            c.request(metodo, caminho, body=corpo, headers=cab or {})
            r = c.getresponse()
            return r.status, dict(r.getheaders()), r.read()
        finally:
            c.close()

    def _api(self, token=None):
        cab = {"Content-Type": "application/json"}
        if token is not None:
            cab["X-Spool-Token"] = token
        return self._req("POST", "/api", json.dumps({"action": "inicio", "data": {}}).encode(), cab)

    def test_token_aleatorio(self):
        self.assertGreaterEqual(len(self.srv.token), 32)
        outro = criar_servidor(self.api, 0)
        try:
            self.assertNotEqual(outro.token, self.srv.token)
        finally:
            outro.server_close()

    def test_sem_token_403(self):
        self.assertEqual(self._api()[0], 403)
        self.assertEqual(self._api("errado")[0], 403)

    def test_com_token_200(self):
        st, _, corpo = self._api(self.srv.token)
        self.assertEqual(st, 200)
        self.assertTrue(json.loads(corpo)["ok"])

    def test_cabecalhos_anti_moldura(self):
        for st, cab, _ in (self._req("GET", "/"), self._api(self.srv.token), self._api()):
            cab = {k.lower(): v for k, v in cab.items()}
            self.assertEqual(cab.get("x-frame-options"), "DENY")
            csp = cab.get("content-security-policy", "")
            self.assertIn("frame-ancestors 'none'", csp)
            self.assertIn("'unsafe-inline'", csp)

    def test_pagina_le_o_token(self):
        corpo = self._req("GET", "/")[2].decode("utf-8")
        self.assertTrue("X-Spool-Token" in corpo, "a página não manda o token")


# ── interface: nenhum dado em texto dentro de on*="..." ─────────────────
class InterfaceSemJsEmAtributo(unittest.TestCase):
    def test_sem_esc_em_on(self):
        html = (Path(__file__).resolve().parent.parent / "spool" / "ui" / "index.html").read_text(encoding="utf-8")
        achados = re.findall(r'on[a-z]+="[^"]*\$\{esc\([^"]*"', html)
        self.assertEqual(achados, [])


if __name__ == "__main__":
    unittest.main()
