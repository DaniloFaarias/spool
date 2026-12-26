"""Testes do app: hub_call (ações da interface) e o servidor do modo navegador.

Rodar: python -m unittest discover -s tests -t .
Usa uma pasta de dados temporária, um banco de demonstração temporário e a impressora "arquivo".
"""
import http.client
import importlib.util
import json
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

from spool import config  # noqa: E402
from spool.app import SpoolAPI, criar_servidor  # noqa: E402


def _gerar_demo(destino: Path) -> Path:
    spec = importlib.util.spec_from_file_location("_gerar_demo_teste", RAIZ / "demo" / "gerar_demo.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.criar(destino)


class BaseApp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp_banco = Path(tempfile.mkdtemp(prefix="spool_banco_"))
        cls.banco = _gerar_demo(cls.tmp_banco / "demo.sqlite")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp_banco, ignore_errors=True)

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="spool_dados_"))
        toml = self.tmp / "spool.toml"
        toml.write_text(
            f'dados = "{(self.tmp / "dados").as_posix()}"\n'
            f'modulos = "{(RAIZ / "modulos").as_posix()}"\n'
            "[banco]\n"
            f'arquivo = "{self.banco.as_posix()}"\n'
            f'consultas = "{(RAIZ / "demo" / "consultas").as_posix()}"\n'
            "[impressora]\n"
            'tipo = "arquivo"\n'
            f'pasta = "{(self.tmp / "dados" / "saida").as_posix()}"\n', encoding="utf-8")
        self.cfg = config.carregar(toml)
        self.api = SpoolAPI(self.cfg, abrir_arquivos=False)

    def tearDown(self):
        self.api.fechar()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def chamar(self, acao, **dados):
        r = self.api.hub_call(acao, json.dumps(dados))
        self.assertIsInstance(r, dict)
        self.assertIn("ok", r)
        return r

    def zpls(self):
        return sorted((self.tmp / "dados" / "saida").glob("*.zpl"))


class Inicio(BaseApp):
    def test_inicio(self):
        r = self.chamar("inicio")
        self.assertTrue(r["ok"])
        self.assertEqual(r["empresa"]["nome"], "Argo Logística")
        ids = {m["id"] for m in r["modulos"]}
        self.assertTrue({"atena", "hefesto"} <= ids)
        atena = next(m for m in r["modulos"] if m["id"] == "atena")
        for chave in ("grupo", "icon", "accent", "recursos", "modo"):
            self.assertIn(chave, atena)
        self.assertEqual(atena["modo"], "grade")
        self.assertTrue(r["impressora"]["ok"])
        self.assertEqual(r["impressora"]["tipo"], "arquivo")
        self.assertIn("code128", r["simbologias"])
        self.assertTrue(r["versao"])

    def test_acao_desconhecida_e_json_invalido(self):
        r = self.api.hub_call("nao_existe", "{}")
        self.assertFalse(r["ok"])
        self.assertIn("desconhecida", r["erro"])
        r = self.api.hub_call("inicio", "{isto não é json")
        self.assertFalse(r["ok"])
        self.assertIn("JSON", r["erro"])
        r = self.api.hub_call("inicio", "[1, 2]")
        self.assertFalse(r["ok"])
        r = self.api.hub_call("../fora", "{}")
        self.assertFalse(r["ok"])
        r = self.api.hub_call(None, None)
        self.assertFalse(r["ok"])

    def test_erro_vira_mensagem(self):
        r = self.chamar("exp_processar", mid="nao_existe", pedido="100001")
        self.assertFalse(r["ok"])
        r = self.chamar("exp_processar", mid="../x", pedido="100001")
        self.assertFalse(r["ok"])
        r = self.chamar("hist_carregar", mid="atena", pedido="999999")
        self.assertFalse(r["ok"])
        self.assertIn("histórico", r["erro"])


class Expedicao(BaseApp):
    def test_fluxo_buscar_processar_imprimir(self):
        r = self.chamar("exp_buscar", mid="atena", pedidos="100001, 100012 999999")
        self.assertTrue(r["ok"])
        self.assertEqual([f["pedido"] for f in r["fila"]], ["100001"])
        self.assertEqual([f["pedido"] for f in r["fora"]], ["100012"])
        self.assertEqual(r["fora"][0]["modulo"], "hefesto")
        self.assertEqual(r["nao_encontrados"], ["999999"])

        r = self.chamar("exp_processar", mid="atena", pedido="100001")
        self.assertTrue(r["ok"], r.get("erro"))
        ped = r["pedido"]
        self.assertEqual(ped["bloqueios"], [])
        self.assertGreater(len(ped["volumes"]), 0)
        self.assertTrue(ped["tamanhos"])

        r = self.chamar("exp_imprimir", mid="atena")
        self.assertTrue(r["ok"], r.get("erro"))
        self.assertEqual(r["total"], len(ped["volumes"]) * 2)          # Atena: 2 cópias
        arqs = self.zpls()
        self.assertEqual(len(arqs), 1)
        texto = arqs[0].read_text(encoding="utf-8")
        self.assertEqual(texto.count("^XA"), r["total"])

        h = self.chamar("hist_listar", mid="atena")
        self.assertEqual([p["pedido"] for p in h["pedidos"]], ["100001"])
        d = self.chamar("hist_carregar", mid="atena", pedido="100001")
        self.assertTrue(d["ok"])
        self.assertEqual(d["doc"]["versoes"][0]["eventos"][0]["origem"], "impressao")

    def test_identificar_cliente_pelo_pedido(self):
        r = self.chamar("exp_identificar", pedidos="100012 100001\n999999, 100012")
        self.assertTrue(r["ok"], r.get("erro"))
        self.assertEqual([(g["modulo"], [f["pedido"] for f in g["fila"]]) for g in r["grupos"]],
                         [("hefesto", ["100012"]), ("atena", ["100001"])])
        self.assertTrue(r["grupos"][0]["label"])
        self.assertEqual(r["nao_encontrados"], ["999999"])
        self.assertEqual(r["sem_modulo"], [])

    def test_identificar_sem_pedido_e_pedidos_demais(self):
        self.assertFalse(self.chamar("exp_identificar", pedidos=" , ")["ok"])
        r = self.chamar("exp_identificar", pedidos=[str(n) for n in range(201)])
        self.assertFalse(r["ok"])
        self.assertIn("200", r["erro"])

    def test_identificar_cliente_sem_modulo(self):
        linhas = {"1": {"PEDIDO": "1", "CLIENTE": "Desconhecido SA"},
                  "2": {"PEDIDO": "2", "CLIENTE": "Outro", "MODULO": "nao_instalado"}}
        self.api.expedicao._donos = lambda lista: linhas
        r = self.chamar("exp_identificar", pedidos="1 2")
        self.assertEqual(r["grupos"], [])
        self.assertEqual([(s["pedido"], s["dono"]) for s in r["sem_modulo"]], [("1", ""), ("2", "nao_instalado")])

    def test_identificar_com_banco_fora_do_ar(self):
        def falha(lista):
            raise RuntimeError("sem conexão")
        self.api.expedicao._donos = falha
        r = self.chamar("exp_identificar", pedidos="100001")
        self.assertFalse(r["ok"])
        self.assertIn("sem conexão", r["erro"])

    def test_imprimir_marcados_e_volume_inexistente(self):
        self.chamar("exp_processar", mid="atena", pedido="100001")
        r = self.chamar("exp_imprimir", mid="atena", volumes=[1])
        self.assertTrue(r["ok"])
        self.assertEqual(r["total"], 2)
        r = self.chamar("exp_imprimir", mid="atena", volumes=[999])
        self.assertFalse(r["ok"])
        r = self.chamar("exp_imprimir", mid="atena", volumes="1")
        self.assertFalse(r["ok"])

    def test_pedido_de_outro_cliente_bloqueia(self):
        r = self.chamar("exp_processar", mid="atena", pedido="100012")
        self.assertTrue(r["ok"])
        self.assertTrue(r["pedido"]["bloqueios"])
        r = self.chamar("exp_imprimir", mid="atena")
        self.assertFalse(r["ok"])
        self.assertEqual(self.zpls(), [])

    def test_imprimir_sem_processar(self):
        r = self.chamar("exp_imprimir", mid="hefesto")
        self.assertFalse(r["ok"])

    def test_planilha_inexistente(self):
        r = self.chamar("exp_planilha", mid="atena", caminho=str(self.tmp / "nao_ha.xlsx"))
        self.assertFalse(r["ok"])
        self.assertIn("não encontrado", r["erro"])

    def test_romaneio_exige_pedido_processado(self):
        r = self.chamar("exp_romaneio", mid="hefesto")
        self.assertFalse(r["ok"])


class Reposicao(BaseApp):
    def _imprimir(self):
        self.chamar("exp_processar", mid="atena", pedido="100001")
        self.assertTrue(self.chamar("exp_imprimir", mid="atena")["ok"])

    def test_hist_buscar_e_reimprimir(self):
        self._imprimir()
        r = self.chamar("hist_buscar", termo="0000")
        self.assertTrue(r["ok"])
        self.assertEqual(r["total"], 1)
        self.assertEqual(r["achados"][0]["modulo"], "atena")
        self.assertEqual(r["achados"][0]["label"], "Atena Têxtil")
        self.assertFalse(self.chamar("hist_buscar", termo="10")["ok"])     # mínimo de 3

        r = self.chamar("hist_reimprimir", mid="atena", pedido="100001", versao=1, volumes=[1, 2])
        self.assertTrue(r["ok"], r.get("erro"))
        self.assertEqual(r["total"], 2)
        self.assertEqual(len(self.zpls()), 2)
        d = self.chamar("hist_carregar", mid="atena", pedido="100001")["doc"]
        eventos = d["versoes"][0]["eventos"]
        self.assertEqual(eventos[-1]["origem"], "reimpressao")
        self.assertEqual(eventos[-1]["volumes"], [1, 2])

        r = self.chamar("hist_reimprimir", mid="atena", pedido="100001", volumes=None, copias=2)
        self.assertTrue(r["ok"])

    def test_apagar(self):
        self._imprimir()
        self.assertFalse(self.chamar("hist_apagar_versao", mid="atena", pedido="100001", versao=9)["ok"])
        r = self.chamar("hist_apagar_pedido", mid="atena", pedido="100001")
        self.assertTrue(r["ok"])
        self.assertEqual(self.chamar("hist_listar", mid="atena")["pedidos"], [])


class Estoque(BaseApp):
    def test_estoque_por_referencia_e_descricao(self):
        r = self.chamar("estoque", termo="MD001")
        self.assertTrue(r["ok"])
        self.assertEqual([i["referencia"] for i in r["itens"]], ["MD001"])
        self.assertGreater(r["itens"][0]["qtde_total"], 0)
        r = self.chamar("estoque", termo="camiseta")
        self.assertIn("MD001", [i["referencia"] for i in r["itens"]])
        r = self.chamar("estoque", termo="AP")
        self.assertTrue(all(i["referencia"].startswith("AP") or "ap" in i["descricao"].lower() for i in r["itens"]))

    def test_curinga_nao_escapa(self):
        r = self.chamar("estoque", termo="%%")
        self.assertTrue(r["ok"])
        self.assertEqual(r["itens"], [])
        self.assertFalse(self.chamar("estoque", termo="a")["ok"])

    def test_lotes(self):
        r = self.chamar("estoque_lotes", referencia="AL001")
        self.assertTrue(r["ok"])
        self.assertTrue(r["lotes"])
        for chave in ("lote", "validade", "endereco", "qtde"):
            self.assertIn(chave, r["lotes"][0])
        self.assertEqual(r["total"], sum(l["qtde"] for l in r["lotes"]))
        vals = [l["validade"] for l in r["lotes"] if l["validade"]]
        self.assertEqual(vals, sorted(vals))


class Layouts(BaseApp):
    def test_carregar_salvar_restaurar_previa(self):
        r = self.chamar("lay_carregar", mid="atena")
        self.assertTrue(r["ok"])
        self.assertFalse(r["editado"])
        ids = {c["id"] for c in r["campos"]}
        self.assertTrue({"pedido", "cliente", "volume", "referencia"} <= ids)
        self.assertEqual(r["amostra"]["referencia"], "MD001")
        lay = r["layout"]

        lay["elementos"].append({"id": "novo", "tipo": "texto", "x": 40, "y": 500, "fonte": 20, "texto": "SPOOL TESTE"})
        r = self.chamar("lay_salvar", mid="atena", layout=lay)
        self.assertTrue(r["ok"], r.get("erro"))
        self.assertTrue((self.tmp / "dados" / "layouts" / "atena.json").exists())
        self.assertTrue(self.chamar("lay_carregar", mid="atena")["editado"])

        p = self.chamar("lay_previa", mid="atena")
        self.assertTrue(p["ok"])
        self.assertTrue(p["zpl"].startswith("^XA"))
        self.assertIn("SPOOL TESTE", p["zpl"])
        self.assertIn("MD001", p["zpl"])
        self.assertEqual(self.zpls(), [])                                   # prévia não imprime

        p = self.chamar("lay_previa", mid="atena", layout={"elementos": [{"tipo": "texto", "x": 1, "y": 1, "texto": "SÓ ISSO"}]})
        self.assertIn("SÓ ISSO", p["zpl"])
        self.assertNotIn("SPOOL TESTE", p["zpl"])

        r = self.chamar("lay_restaurar", mid="atena")
        self.assertTrue(r["ok"])
        self.assertFalse(r["editado"])
        self.assertNotIn("SPOOL TESTE", self.chamar("lay_previa", mid="atena")["zpl"])
        r = self.chamar("lay_desfazer", mid="atena")
        self.assertTrue(r["ok"])
        self.assertIn("SPOOL TESTE", self.chamar("lay_previa", mid="atena")["zpl"])

    def test_salvar_invalido_e_teste(self):
        self.assertFalse(self.chamar("lay_salvar", mid="atena", layout="x")["ok"])
        self.assertFalse(self.chamar("lay_salvar", mid="atena", layout={"elementos": [{"tipo": "bomba"}]})["ok"])
        r = self.chamar("lay_teste", mid="hefesto")
        self.assertTrue(r["ok"], r.get("erro"))
        self.assertEqual(len(self.zpls()), 1)
        self.assertNotIn("zpl", r)

    def test_desfazer_sem_anterior(self):
        r = self.chamar("lay_desfazer", mid="hefesto")
        self.assertFalse(r["ok"])


class Modelos(BaseApp):
    ZPL = "^XA^FO50,50^A0N,40,40^FDPALLET^FS^FO50,120^A0N,30,30^FD{codigo}^FS^XZ"

    def test_criar_editar_e_imprimir_avulsa(self):
        self.assertEqual(self.chamar("mod_listar")["modelos"], [])
        imp = self.chamar("mod_importar_zpl", zpl=self.ZPL)
        self.assertTrue(imp["ok"], imp.get("erro"))
        r = self.chamar("mod_criar", nome="Pallet", origem="zpl", zpl=self.ZPL, campos="codigo")
        self.assertTrue(r["ok"], r.get("erro"))
        self.assertEqual(r["id"], "@pallet")
        self.assertEqual(len(self.chamar("mod_listar")["modelos"]), 1)

        lay = self.chamar("lay_carregar", mid="@pallet")
        self.assertTrue(lay["ok"])
        self.assertTrue(lay["modelo"])
        self.assertIn("codigo", {c["id"] for c in lay["campos"]})
        p = self.chamar("lay_previa", mid="@pallet")
        self.assertIn("PALLET", p["zpl"])
        self.assertTrue(self.chamar("lay_salvar", mid="@pallet", layout=lay["layout"])["ok"])

        r = self.chamar("mod_chamar", mid="@pallet", funcao="avulsa_imprimir",
                        payload={"linhas": [{"codigo": "A1"}, {"codigo": "A2"}], "copias": 1})
        self.assertTrue(r["ok"], r.get("erro"))
        self.assertEqual(r["total"], 2)
        info = self.chamar("mod_chamar", mid="@pallet", funcao="avulsa_info")
        self.assertTrue(info["ok"])
        self.assertEqual(len(info["historico"]), 1)

    def test_escolher_arquivo_sem_janela(self):
        r = self.chamar("escolher_arquivo")
        self.assertFalse(r["ok"])
        self.assertTrue(r.get("navegador"))


class Servidor(BaseApp):
    def setUp(self):
        super().setUp()
        self.srv = criar_servidor(self.api, 0)
        self.porta = self.srv.server_address[1]
        self.t = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.t.start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        super().tearDown()

    def _req(self, metodo, caminho, corpo=None, cab=None):
        cab = dict(cab or {})
        if metodo == "POST":
            cab.setdefault("X-Spool-Token", self.srv.token)    # token da sessão (ver test_correcoes_app)
        c = http.client.HTTPConnection("127.0.0.1", self.porta, timeout=10)
        try:
            c.request(metodo, caminho, body=corpo, headers=cab)
            r = c.getresponse()
            return r.status, r.getheader("Content-Type") or "", r.read()
        finally:
            c.close()

    def test_so_escuta_local(self):
        self.assertEqual(self.srv.server_address[0], "127.0.0.1")

    def test_pagina_e_api(self):
        st, tipo, corpo = self._req("GET", "/")
        self.assertEqual(st, 200)
        self.assertIn("text/html", tipo)
        self.assertIn(b"<title>Spool</title>", corpo)

        dados = json.dumps({"action": "inicio", "data": {}}).encode()
        st, tipo, corpo = self._req("POST", "/api", dados, {"Content-Type": "application/json"})
        self.assertEqual(st, 200)
        r = json.loads(corpo)
        self.assertTrue(r["ok"])
        self.assertEqual(r["empresa"]["nome"], "Argo Logística")

        dados = json.dumps({"action": "exp_buscar", "data": {"mid": "atena", "pedidos": "100001"}}).encode()
        r = json.loads(self._req("POST", "/api", dados, {"Content-Type": "application/json"})[2])
        self.assertEqual(r["fila"][0]["pedido"], "100001")

    def test_recusas(self):
        self.assertEqual(self._req("GET", "/../spool/app.py")[0], 404)
        self.assertEqual(self._req("GET", "/", cab={"Host": "maligno.exemplo:80"})[0], 403)
        dados = json.dumps({"action": "inicio"}).encode()
        self.assertEqual(self._req("POST", "/api", dados, {"Content-Type": "text/plain"})[0], 415)
        self.assertEqual(self._req("POST", "/api", dados, {"Content-Type": "application/json",
                                                         "Origin": "http://maligno.exemplo"})[0], 403)
        st, _, corpo = self._req("POST", "/api", b"{quebrado", {"Content-Type": "application/json"})
        self.assertEqual(st, 400)
        self.assertFalse(json.loads(corpo)["ok"])
        st, _, corpo = self._req("POST", "/api", json.dumps({"action": "xyz"}).encode(), {"Content-Type": "application/json"})
        self.assertEqual(st, 200)
        self.assertFalse(json.loads(corpo)["ok"])


if __name__ == "__main__":
    unittest.main()
