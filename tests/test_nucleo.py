"""Testes do núcleo: módulos, layout, histórico e expedição. Rodar: python -m unittest discover -s tests -t ."""
import gzip
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

RAIZ = Path(__file__).resolve().parent.parent
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

from spool.nucleo.expedicao import Expedicao, montar_grade, montar_itens, chave_tamanho  # noqa: E402
from spool.nucleo.historico import Historico, nome_arquivo  # noqa: E402
from spool.nucleo.layout import Layouts, validar_layout  # noqa: E402
from spool.nucleo.modulos import Modulos, norm_cli  # noqa: E402

PASTA_MODULOS = RAIZ / "modulos"
TEM_BANCO = (RAIZ / "spool" / "banco" / "__init__.py").exists() and (RAIZ / "spool" / "banco" / "sqlite.py").exists()
TEM_MOTOR = (RAIZ / "spool" / "zpl" / "motor.py").exists()


# ── dublês ───────────────────────────────────────────────────────────────
COLS_DONO = ["PEDIDO", "MODULO", "CLIENTE", "PEDIDO_CLIENTE", "STATUS"]
COLS_ITENS = ["PEDIDO", "PEDIDO_CLIENTE", "CLIENTE", "REFERENCIA", "DESCRICAO", "COR", "TAMANHO",
              "EAN", "UNIDADE", "QUANTIDADE", "QTDE_ENTREGAR"]


class BancoFalso:
    def __init__(self, donos, itens):
        self.donos = donos            # [tupla COLS_DONO]
        self.itens = itens            # [tupla COLS_ITENS]
        self.chamadas = []

    def consultar(self, modulo, nome, params=()):
        self.chamadas.append((modulo, nome, params))
        pedidos = [str(p) for p in params[0]]
        if nome == "hub/cliente_pedido":
            if modulo != "@hub":
                raise PermissionError(nome)
            return {"colunas": COLS_DONO, "linhas": [l for l in self.donos if l[0] in pedidos]}
        if nome == "comum/pedido_itens":
            return {"colunas": COLS_ITENS, "linhas": [l for l in self.itens if l[0] in pedidos]}
        raise KeyError(nome)

    def para_modulo(self, modulo):
        return lambda nome, *params: self.consultar(modulo, nome, params)


class MotorFalso:
    def __init__(self, erro_no_vol=None):
        self.chamadas = []
        self.erro_no_vol = erro_no_vol

    def zpl_etiqueta(self, layout, campos, volume=None, tamanhos=None, opcoes=None):
        self.chamadas.append({"campos": campos, "volume": volume, "tamanhos": tamanhos, "opcoes": opcoes})
        if self.erro_no_vol is not None and volume and volume.get("vol") == self.erro_no_vol:
            raise ValueError("cores demais")
        return f"^XA^FD{campos['pedido']} {campos['volume']}^FS^XZ\n"


class ImpressoraFalsa:
    nome = "impressora de teste"

    def __init__(self):
        self.enviados = []

    def enviar(self, zpl):
        self.enviados.append(zpl)
        return "arquivo de teste"

    def etiquetas(self):
        return sum(z.count("^XA") for z in self.enviados)


def item(ped, ref, cor, tam, qtd, ean="2000000000015", cliente="Atena Têxtil", pc="AT-1", entregar=None):
    return (ped, pc, cliente, ref, f"Produto {ref}", cor, tam, ean, "PC", qtd, qtd if entregar is None else entregar)


DONOS = [
    ("100001", "atena", "Atena Têxtil", "AT-1", "aberto"),
    ("100002", "atena", "Atena Têxtil", "AT-2", "aberto"),
    ("100011", "hefesto", "Hefesto Autopeças", "HF-1", "aberto"),
    ("100050", "", "Hefesto Autopeças Filial Sul", "HF-9", "aberto"),
    ("100060", "", "Cliente Sem Modulo", "XX-1", "aberto"),
]
ITENS = [
    # 100001: MD001 PRETO 20+20+20 = 60, MD001 AZUL 10, MD002 BRANCO 5 → 75 peças
    item("100001", "MD001", "PRETO", "M", 20), item("100001", "MD001", "PRETO", "P", 20),
    item("100001", "MD001", "PRETO", "GG", 20), item("100001", "MD001", "AZUL", "G", 10),
    item("100001", "MD002", "BRANCO", "P", 5),
    # 100002: um item sem EAN
    item("100002", "MD003", "VERDE", "M", 6, ean=""),
    # 100011: autopeças
    item("100011", "AP001", None, None, 25, cliente="Hefesto Autopeças", pc="HF-1"),
    item("100011", "AP002", None, None, 7, cliente="Hefesto Autopeças", pc="HF-1"),
]


class _ComDados(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dados = Path(self._tmp.name) / "dados"
        self.modulos = Modulos(PASTA_MODULOS)
        self.layouts = Layouts(self.dados, self.modulos)
        self.hist = Historico(self.dados)

    def tearDown(self):
        self._tmp.cleanup()


# ── módulos ──────────────────────────────────────────────────────────────
class TestModulos(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.pasta = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def _mod(self, mid, meta, regras=None, layout=True):
        p = self.pasta / mid
        p.mkdir()
        (p / "modulo.json").write_text(json.dumps(meta), encoding="utf-8")
        if layout:
            (p / "layout.json").write_text(json.dumps({"versao": 3, "elementos": []}), encoding="utf-8")
        if regras:
            (p / "regras.py").write_text(regras, encoding="utf-8")

    def test_exemplos_validos(self):
        m = Modulos(PASTA_MODULOS)
        ids = [x["id"] for x in m.listar()]
        self.assertIn("atena", ids)
        self.assertIn("hefesto", ids)
        self.assertEqual(m.erros, {})
        at = m.obter("atena")
        self.assertEqual(at.meta["copias"], 2)
        self.assertEqual(at.meta["volumes"]["modo"], "grade")
        self.assertIsNone(at.regras)

    def test_padroes_e_invalidos(self):
        self._mod("ok_1", {})
        self._mod("ruim", {"volumes": {"modo": "xyz"}})
        self._mod("outro", {"id": "diferente"})
        (self.pasta / "Maiusculo").mkdir()
        (self.pasta / "Maiusculo" / "modulo.json").write_text("{}", encoding="utf-8")
        m = Modulos(self.pasta)
        lista = m.listar()
        self.assertEqual([x["id"] for x in lista], ["ok_1"])
        x = lista[0]
        self.assertEqual((x["label"], x["icon"], x["copias"], x["volumes"]["modo"]), ("OK_1", "OK", 1, "unico"))
        self.assertEqual(set(m.erros), {"ruim", "outro"})
        with self.assertRaises(ValueError):
            m.obter("../x")
        with self.assertRaises(KeyError):
            m.obter("nao_existe")

    def test_regras_isoladas(self):
        self._mod("com_regra", {}, regras="def conferir(pedido):\n    return ['regra']\n")
        mod = Modulos(self.pasta).obter("com_regra")
        self.assertEqual(mod.regras.__name__, "_spool_mod_com_regra")
        self.assertEqual(mod.gancho("conferir")({}), ["regra"])
        self.assertIsNone(mod.gancho("montar_volumes"))

    def test_regras_com_erro(self):
        self._mod("quebrado", {}, regras="def x(:\n")
        with self.assertRaises(ValueError):
            Modulos(self.pasta).obter("quebrado")
        self.assertNotIn("_spool_mod_quebrado", sys.modules)

    def test_cliente_para_modulo(self):
        self.assertEqual(norm_cli("Atena Têxtil - Loja 3"), "ATENA TEXTIL LOJA 3")
        self._mod("curto", {"label": "Atena", "recursos": {"impressao": True}})
        self._mod("longo", {"label": "Outro", "clientes_banco": ["Atena Têxtil Sul"], "recursos": {"impressao": True}})
        self._mod("sem_imp", {"label": "Atena Têxtil Sul Loja", "recursos": {}})
        m = Modulos(self.pasta)
        self.assertEqual(m.modulo_do_cliente("ATENA TÊXTIL SUL LOJA 2"), "longo")   # prefixo mais longo vence
        self.assertEqual(m.modulo_do_cliente("Atena Têxtil Norte"), "curto")
        self.assertEqual(m.modulo_do_cliente("Atenas Modas"), "")                  # palavra inteira
        self.assertEqual(m.modulo_do_cliente(""), "")


# ── layout ───────────────────────────────────────────────────────────────
class TestLayout(_ComDados):
    def test_padrao_dos_exemplos(self):
        for mid in ("atena", "hefesto"):
            lay = self.layouts.carregar(mid)
            self.assertEqual((lay["versao"], lay["largura"], lay["altura"]), (3, 800, 560))
            tipos = {e["tipo"] for e in lay["elementos"]}
            self.assertTrue({"caixa", "texto", "barcode"} <= tipos)
            self.assertTrue(all(e["simb"] == "code128" for e in lay["elementos"] if e["tipo"] == "barcode"))
        self.assertIn("tabela", {e["tipo"] for e in self.layouts.carregar("atena")["elementos"]})

    def test_salvar_bak_restaurar(self):
        arq = self.dados / "layouts" / "atena.json"
        bak = self.dados / "layouts" / "atena.bak.json"
        lay = self.layouts.carregar("atena")
        lay["largura"] = 600
        self.layouts.salvar("atena", lay)
        self.assertTrue(arq.exists())
        self.assertFalse(bak.exists())
        self.assertEqual(self.layouts.carregar("atena")["largura"], 600)
        lay["largura"] = 700
        self.layouts.salvar("atena", lay)
        self.assertEqual(json.loads(bak.read_text(encoding="utf-8"))["largura"], 600)
        self.assertEqual(self.layouts.desfazer("atena")["largura"], 600)
        padrao = self.layouts.restaurar("atena")
        self.assertEqual(padrao["largura"], 800)
        self.assertFalse(arq.exists())
        self.assertTrue(bak.exists())                       # o editado não some
        self.assertEqual(self.layouts.carregar("atena")["largura"], 800)
        # o padrão do repositório não foi tocado
        self.assertEqual(json.loads((PASTA_MODULOS / "atena" / "layout.json").read_text(encoding="utf-8"))["largura"], 800)

    def test_editado_ilegivel_usa_padrao(self):
        (self.dados / "layouts").mkdir(parents=True)
        (self.dados / "layouts" / "atena.json").write_text("{quebrado", encoding="utf-8")
        self.assertEqual(self.layouts.carregar("atena")["largura"], 800)

    def test_validar(self):
        with self.assertRaises(ValueError):
            validar_layout({"elementos": "x"})
        with self.assertRaises(ValueError):
            validar_layout({"elementos": [{"tipo": "foguete"}]})
        with self.assertRaises(ValueError):
            validar_layout({"elementos": [{"tipo": "caixa"}] * 301})
        lay = validar_layout({
            "largura": 99999, "altura": "abc", "global": {"escala": 9},
            "elementos": [
                {"id": "a", "tipo": "texto", "fonte": 1, "campo": "../x", "align": "Z", "texto": "t" * 500},
                {"id": "a", "tipo": "barcode", "simb": "inexistente", "h": 5, "campo": "pedido"},
                {"tipo": "tabela"}, {"tipo": "tabela"},
                {"tipo": "linha", "w": 0, "orient": "x"},
                {"tipo": "imagem", "hex": "zz"},
            ]})
        self.assertEqual((lay["largura"], lay["altura"], lay["global"]["escala"]), (2000, 560, 1.5))
        t, b = lay["elementos"][0], lay["elementos"][1]
        self.assertEqual((t["fonte"], t["campo"], t["align"], len(t["texto"])), (5, "", "L", 120))
        self.assertEqual((b["id"], b["simb"], b["h"], b["campo"]), ("a_2", "code128", 10, "pedido"))
        self.assertEqual(sum(1 for e in lay["elementos"] if e["tipo"] == "tabela"), 1)
        self.assertEqual((lay["elementos"][3]["w"], lay["elementos"][3]["orient"]), (1, "H"))
        self.assertEqual(lay["elementos"][4]["hex"], "")
        self.assertEqual(validar_layout({"elementos": [{"tipo": "texto", "campo": "x"}]}, {"y"})["elementos"][0]["campo"], "")


# ── histórico ────────────────────────────────────────────────────────────
def _pedido(vols, ped="100001"):
    return {"pedido": ped, "pedido_cliente": "AT-1", "cliente": "Atena Têxtil", "tamanhos": ["P", "M"],
            "volumes": [{"vol": i, "total_vol": vols, "pedido": ped, "grade": [], "total": 10, "extra": {}}
                        for i in range(1, vols + 1)]}


class TestHistorico(_ComDados):
    def test_versoes_e_eventos(self):
        with mock.patch.dict(os.environ, {"COMPUTERNAME": "CAIXA-01"}):
            r1 = self.hist.registrar("atena", "impressao", _pedido(2))
            r2 = self.hist.registrar("atena", "reimpressao", _pedido(2), volumes=[2])
            r3 = self.hist.registrar("atena", "impressao", _pedido(3))
            r4 = self.hist.registrar("atena", "pdf", _pedido(2), versao=1)
        self.assertEqual([(r["versao"], r["nova"]) for r in (r1, r2, r3, r4)],
                         [(1, True), (1, False), (2, True), (1, False)])
        arq = self.dados / "historico" / "atena" / nome_arquivo("100001")
        self.assertTrue(arq.exists())
        self.assertTrue(arq.with_name(arq.name + ".bak").exists())
        with gzip.open(arq, "rt", encoding="utf-8") as f:
            doc = json.load(f)
        self.assertEqual(doc, self.hist.carregar("atena", "100001"))
        self.assertEqual((doc["pedido"], doc["modulo"], len(doc["versoes"])), ("100001", "atena", 2))
        v1 = doc["versoes"][0]
        self.assertEqual([e["origem"] for e in v1["eventos"]], ["impressao", "reimpressao", "pdf"])
        self.assertEqual(v1["eventos"][1]["volumes"], [2])
        self.assertNotIn("volumes", v1["eventos"][0])
        self.assertEqual(v1["eventos"][0]["posto"], "CAIXA-01")
        self.assertEqual((v1["total_volumes"], v1["total_pecas"]), (2, 20))
        texto = json.dumps(doc)
        for chave in ('"quem"', '"usuario"'):
            self.assertNotIn(chave, texto)
        self.assertEqual(Historico.versao(doc)["id"], 2)
        with self.assertRaises(ValueError):
            self.hist.registrar("atena", "qualquer", _pedido(1))

    def test_posto_padrao(self):
        with mock.patch.dict(os.environ, {"COMPUTERNAME": ""}):
            self.hist.registrar("atena", "impressao", _pedido(1))
        self.assertEqual(self.hist.carregar("atena", "100001")["versoes"][0]["eventos"][0]["posto"], "posto")

    def test_listar_buscar_apagar(self):
        self.hist.registrar("atena", "impressao", _pedido(1, "100001"))
        self.hist.registrar("atena", "impressao", _pedido(1, "200002"))
        self.hist.registrar("hefesto", "impressao", _pedido(2, "100011"))
        self.assertEqual({r["pedido"] for r in self.hist.listar("atena")}, {"100001", "200002"})
        achados = self.hist.buscar("1000")
        self.assertEqual({(a["modulo"], a["pedido"]) for a in achados}, {("atena", "100001"), ("hefesto", "100011")})
        self.assertEqual(self.hist.buscar("x-y-z-999"), [])
        with self.assertRaises(ValueError):
            self.hist.buscar("10")
        self.hist.registrar("hefesto", "impressao", _pedido(3, "100011"))
        r = self.hist.apagar_versao("hefesto", "100011", 1)
        self.assertFalse(r["pedido_apagado"])
        self.assertEqual([v["id"] for v in self.hist.carregar("hefesto", "100011")["versoes"]], [2])
        with self.assertRaises(LookupError):
            self.hist.apagar_versao("hefesto", "100011", 7)
        r = self.hist.apagar_versao("hefesto", "100011", 2)
        self.assertTrue(r["pedido_apagado"])
        with self.assertRaises(LookupError):
            self.hist.carregar("hefesto", "100011")
        self.hist.apagar_pedido("atena", "200002")
        self.assertEqual([r["pedido"] for r in self.hist.listar("atena")], ["100001"])

    def test_corrompido_recomeca(self):
        arq = self.dados / "historico" / "atena" / nome_arquivo("100001")
        arq.parent.mkdir(parents=True)
        arq.write_bytes(b"lixo")
        self.hist.registrar("atena", "impressao", _pedido(1))
        self.assertTrue(arq.with_name(arq.name + ".corrompido").exists())
        self.assertEqual(len(self.hist.carregar("atena", "100001")["versoes"]), 1)

    def test_pedido_com_caracteres_estranhos(self):
        self.hist.registrar("atena", "impressao", _pedido(1, "../../x"))
        self.assertEqual(len(list((self.dados / "historico" / "atena").glob("*.json.gz"))), 1)


# ── volumes ──────────────────────────────────────────────────────────────
def _linhas(tuplas):
    return [dict(zip(COLS_ITENS, t)) for t in tuplas]


class TestVolumes(unittest.TestCase):
    def test_ordem_tamanhos(self):
        self.assertEqual(sorted(["GG", "P", "36", "G", "M", "ZZ", "34"], key=chave_tamanho([])),
                         ["34", "36", "P", "M", "G", "GG", "ZZ"])
        self.assertEqual(sorted(["P", "M", "G"], key=chave_tamanho(["G", "M", "P"])), ["G", "M", "P"])

    def test_grade_max_por_volume(self):
        vols = montar_grade(_linhas([t for t in ITENS if t[0] == "100001"]), 48, 5, [])
        self.assertEqual([v["total"] for v in vols], [48, 22, 5])
        self.assertTrue(all(v["total"] <= 48 for v in vols))
        self.assertEqual(sum(v["total"] for v in vols), 75)
        self.assertEqual([v["extra"]["referencia"] for v in vols], ["MD001", "MD001", "MD002"])
        v1 = vols[0]["grade"]
        self.assertEqual(v1, [{"cor": "PRETO", "fim": "", "tams": {"P": 20, "M": 20, "GG": 8}, "tt": 48}])
        v2 = vols[1]["grade"]
        self.assertEqual(v2[0], {"cor": "PRETO", "fim": "", "tams": {"GG": 12}, "tt": 12})
        self.assertEqual(v2[1]["tams"], {"G": 10})
        for v in vols:
            self.assertEqual(v["total"], sum(g["tt"] for g in v["grade"]))
            for g in v["grade"]:
                self.assertEqual(g["tt"], sum(g["tams"].values()))

    def test_grade_max_cores(self):
        linhas = _linhas([item("1", "R", f"COR{i}", "P", 1) for i in range(7)])
        vols = montar_grade(linhas, 0, 5, [])
        self.assertEqual([len(v["grade"]) for v in vols], [5, 2])

    def test_itens(self):
        vols = montar_itens(_linhas([t for t in ITENS if t[0] == "100011"]), 20)
        self.assertEqual([v["total"] for v in vols], [20, 12])
        self.assertEqual(vols[1]["grade"][0]["referencia"], "AP001")
        self.assertEqual(vols[1]["grade"][1]["referencia"], "AP002")
        self.assertEqual(vols[1]["extra"]["referencia"], "DIVERSOS")
        self.assertTrue(all(g["tams"] == {} for v in vols for g in v["grade"]))


# ── expedição (dublês) ───────────────────────────────────────────────────
class TestExpedicao(_ComDados):
    def setUp(self):
        super().setUp()
        self.banco = BancoFalso(DONOS, ITENS)
        self.motor = MotorFalso()
        self.imp = ImpressoraFalsa()
        self.exp = Expedicao(self.banco, self.modulos, self.layouts, self.hist, self.imp, motor=self.motor)

    def test_buscar_separa_outro_cliente(self):
        r = self.exp.buscar("atena", ["100001", "100011", " 100001", "999999", "100050", "100060"])
        self.assertTrue(r["ok"])
        self.assertEqual([f["pedido"] for f in r["fila"]], ["100001", "100060"])     # sem dono fica na fila
        self.assertEqual([(f["pedido"], f["modulo"]) for f in r["fora"]],
                         [("100011", "hefesto"), ("100050", "hefesto")])            # 100050 pelo nome do cliente
        self.assertEqual(r["fora"][0]["label"], "Hefesto Autopeças")
        self.assertEqual(r["nao_encontrados"], ["999999"])
        self.assertEqual(self.banco.chamadas[0][:2], ("@hub", "hub/cliente_pedido"))
        self.assertFalse(self.exp.buscar("atena", [])["ok"])

    def test_processar_moda(self):
        p = self.exp.processar("atena", "100001")
        self.assertEqual((p["pedido"], p["pedido_cliente"], p["cliente"], p["modulo"]),
                         ("100001", "AT-1", "Atena Têxtil", "atena"))
        self.assertEqual(p["tamanhos"], ["P", "M", "G", "GG"])
        self.assertEqual([v["total"] for v in p["volumes"]], [48, 22, 5])
        self.assertEqual([(v["vol"], v["total_vol"], v["pedido"]) for v in p["volumes"]],
                         [(1, 3, "100001"), (2, 3, "100001"), (3, 3, "100001")])
        self.assertEqual(p["bloqueios"], [])
        self.assertEqual(p["volumes"][2]["extra"]["campos"]["descricao"], "Produto MD002")
        # comum/pedido_itens pelo para_modulo do módulo
        self.assertIn(("atena", "comum/pedido_itens", (["100001"],)), self.banco.chamadas)

    def test_processar_itens(self):
        p = self.exp.processar("hefesto", "100011")
        self.assertEqual([v["total"] for v in p["volumes"]], [20, 12])
        self.assertEqual(p["tamanhos"], [])
        self.assertEqual(p["bloqueios"], [])

    def test_bloqueios(self):
        p = self.exp.processar("atena", "100011")                 # pedido de outro cliente
        self.assertTrue(any("outro cliente" in b for b in p["bloqueios"]))
        r = self.exp.imprimir("atena")
        self.assertFalse(r["ok"])
        self.assertEqual(self.imp.enviados, [])
        p = self.exp.processar("atena", "100002")                 # sem EAN
        self.assertTrue(any("sem EAN" in b for b in p["bloqueios"]))
        self.assertFalse(self.exp.imprimir("atena")["ok"])
        p = self.exp.processar("atena", "555555")                 # não existe
        self.assertTrue(p["bloqueios"])
        self.assertFalse(self.exp.imprimir("atena")["ok"])
        self.assertEqual(self.imp.enviados, [])
        self.assertEqual(self.hist.listar("atena"), [])

    def test_imprimir_sem_processar(self):
        r = self.exp.imprimir("hefesto")
        self.assertFalse(r["ok"])

    def test_imprimir_copias_e_historico(self):
        self.exp.processar("atena", "100001")
        r = self.exp.imprimir("atena")
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["total"], 6)                           # 3 volumes × 2 cópias
        self.assertEqual(self.imp.etiquetas(), 6)
        self.assertEqual(len(self.imp.enviados), 1)               # um envio só
        self.assertIn("arquivo de teste", r["msg"])
        c = self.motor.chamadas[0]
        self.assertEqual(c["tamanhos"], ["P", "M", "G", "GG"])
        self.assertEqual(c["opcoes"], {"max_cores": 5})
        self.assertEqual(c["campos"]["volume"], "1/3")
        self.assertEqual((c["campos"]["pecas"], c["campos"]["referencia"]), (48, "MD001"))
        for k in ("pedido", "pedido_cliente", "cliente", "vol", "total_vol", "volume"):
            self.assertIn(k, c["campos"])
        doc = self.hist.carregar("atena", "100001")
        self.assertEqual(len(doc["versoes"]), 1)
        self.assertEqual(doc["versoes"][0]["eventos"][0]["origem"], "impressao")
        self.assertEqual(doc["versoes"][0]["total_pecas"], 75)

    def test_imprimir_parcial(self):
        self.exp.processar("hefesto", "100011")
        r = self.exp.imprimir("hefesto", volumes=[2])
        self.assertEqual((r["ok"], r["total"]), (True, 1))
        ev = self.hist.carregar("hefesto", "100011")["versoes"][0]["eventos"][0]
        self.assertEqual(ev["volumes"], [2])
        self.assertFalse(self.exp.imprimir("hefesto", volumes=[9])["ok"])

    def test_erro_no_motor_nao_envia_nada(self):
        exp = Expedicao(self.banco, self.modulos, self.layouts, self.hist, self.imp, motor=MotorFalso(erro_no_vol=3))
        exp.processar("atena", "100001")
        r = exp.imprimir("atena")
        self.assertFalse(r["ok"])
        self.assertIn("Volume 3", r["erro"])
        self.assertEqual(self.imp.enviados, [])
        self.assertEqual(self.hist.listar("atena"), [])

    def test_reimprimir_do_historico(self):
        self.exp.processar("atena", "100001")
        self.exp.imprimir("atena")
        self.banco.itens = []                                      # reimpressão não usa o banco
        n = len(self.banco.chamadas)
        self.motor.chamadas.clear()
        r = self.exp.reimprimir("atena", "100001", volumes=[3])
        self.assertTrue(r["ok"], r)
        self.assertEqual((r["total"], r["versao"]), (1, 1))
        self.assertEqual(len(self.banco.chamadas), n)
        c = self.motor.chamadas[0]
        self.assertEqual((c["campos"]["volume"], c["campos"]["descricao"]), ("3/3", "Produto MD002"))
        self.assertEqual(c["tamanhos"], ["P"])                       # só os tamanhos da referência MD002
        ev = self.hist.carregar("atena", "100001")["versoes"][0]["eventos"]
        self.assertEqual([e["origem"] for e in ev], ["impressao", "reimpressao"])
        self.assertEqual(ev[1]["volumes"], [3])
        self.assertFalse(self.exp.reimprimir("atena", "100001", volumes=[8])["ok"])
        self.assertFalse(self.exp.reimprimir("atena", "100001", versao=5)["ok"])
        self.assertFalse(self.exp.reimprimir("atena", "777777")["ok"])

    def test_teste_etiqueta(self):
        r = self.exp.teste("atena")
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["total"], 1)
        c = self.motor.chamadas[0]
        self.assertEqual(c["campos"]["referencia"], "MD001")
        self.assertEqual(c["tamanhos"], ["P", "M", "G", "GG"])
        self.assertEqual(self.hist.listar("atena"), [])
        self.assertFalse(self.exp.teste("atena", layout={"elementos": "ruim"})["ok"])
        self.assertTrue(self.exp.teste("hefesto", layout=self.layouts.padrao("hefesto"))["ok"])

    def test_sem_impressora(self):
        exp = Expedicao(self.banco, self.modulos, self.layouts, self.hist, None, motor=self.motor)
        exp.processar("hefesto", "100011")
        self.assertFalse(exp.imprimir("hefesto")["ok"])


class TestGanchos(unittest.TestCase):
    """regras.py sobrepõe montar_volumes, campos_etiqueta e conferir."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        base = Path(self._tmp.name)
        pasta = base / "modulos"
        shutil.copytree(PASTA_MODULOS / "hefesto", pasta / "hefesto")
        (pasta / "hefesto" / "regras.py").write_text(
            "def montar_volumes(itens, meta):\n"
            "    return [{'grade': [], 'total': 1, 'extra': {}} for _ in itens]\n"
            "def campos_etiqueta(volume, pedido):\n"
            "    return {'cliente': 'TROCADO'}\n"
            "def conferir(pedido):\n"
            "    return ['bloqueio da regra'] if pedido['pedido'] == '100011' and len(pedido['volumes']) > 5 else []\n",
            encoding="utf-8")
        mods = Modulos(pasta)
        self.motor, self.imp = MotorFalso(), ImpressoraFalsa()
        self.exp = Expedicao(BancoFalso(DONOS, ITENS), mods, Layouts(base / "dados", mods),
                             Historico(base / "dados"), self.imp, motor=self.motor)

    def tearDown(self):
        self._tmp.cleanup()

    def test_ganchos(self):
        p = self.exp.processar("hefesto", "100011")
        self.assertEqual([(v["vol"], v["total_vol"]) for v in p["volumes"]], [(1, 2), (2, 2)])
        self.assertEqual(p["bloqueios"], [])
        self.assertTrue(self.exp.imprimir("hefesto")["ok"])
        self.assertEqual(self.motor.chamadas[0]["campos"]["cliente"], "TROCADO")


# ── integração com o banco SQLite real de demo ───────────────────────────
@unittest.skipUnless(TEM_BANCO, "spool.banco ainda não existe")
class TestIntegracaoBanco(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from spool.banco import Banco
        from spool.banco.sqlite import SQLiteDriver
        sys.path.insert(0, str(RAIZ / "demo"))
        import gerar_demo
        cls._tmp = tempfile.TemporaryDirectory()
        base = Path(cls._tmp.name)
        arq = gerar_demo.criar(base / "demo.sqlite")
        cls.banco = Banco(RAIZ / "demo" / "consultas", SQLiteDriver(arq))
        cls.base = base

    @classmethod
    def tearDownClass(cls):
        drv = getattr(cls.banco, "driver", None)
        if hasattr(drv, "fechar"):
            drv.fechar()
        cls._tmp.cleanup()

    def _exp(self, motor):
        mods = Modulos(PASTA_MODULOS)
        dados = Path(tempfile.mkdtemp(dir=self.base))
        self.imp = ImpressoraFalsa()
        return Expedicao(self.banco, mods, Layouts(dados, mods), Historico(dados), self.imp, motor=motor)

    def test_buscar_e_processar(self):
        exp = self._exp(MotorFalso())
        r = exp.buscar("atena", ["100001", "100011", "100005"])
        self.assertTrue(r["ok"], r)
        self.assertEqual([f["pedido"] for f in r["fila"]], ["100001", "100005"])
        self.assertEqual([(f["pedido"], f["modulo"]) for f in r["fora"]], [("100011", "hefesto")])
        p = exp.processar("atena", "100001")
        self.assertEqual(p["bloqueios"], [])
        self.assertTrue(p["volumes"])
        self.assertTrue(all(v["total"] <= 48 for v in p["volumes"]))
        self.assertEqual(p["tamanhos"], [t for t in ["P", "M", "G", "GG"] if t in p["tamanhos"]])
        self.assertEqual(p["total_pecas"], sum(int(i["QTDE_ENTREGAR"]) for i in p["itens"] if i["QTDE_ENTREGAR"] > 0))
        h = exp.processar("hefesto", "100011")
        self.assertTrue(h["volumes"])
        self.assertTrue(all(v["total"] <= 20 for v in h["volumes"]))
        self.assertTrue(any("outro cliente" in b for b in exp.processar("hefesto", "100001")["bloqueios"]))

    @unittest.skipUnless(TEM_MOTOR, "spool.zpl.motor ainda não existe")
    def test_imprimir_com_motor_real(self):
        from spool.zpl import motor
        exp = self._exp(motor)
        exp.processar("atena", "100001")
        r = exp.imprimir("atena")
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.imp.etiquetas(), r["total"])
        self.assertIn("^XZ", self.imp.enviados[0])
        self.assertTrue(exp.teste("hefesto")["ok"])


if __name__ == "__main__":
    unittest.main()
