"""Testes da importação por planilha e de Expedicao.processar_linhas. Rodar: python -m unittest discover -s tests -t ."""
import builtins
import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

RAIZ = Path(__file__).resolve().parent.parent
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

from spool import planilha  # noqa: E402
from spool.nucleo.expedicao import Expedicao  # noqa: E402
from spool.nucleo.historico import Historico  # noqa: E402
from spool.nucleo.layout import Layouts  # noqa: E402
from spool.nucleo.modulos import Modulos  # noqa: E402

PASTA_MODULOS = RAIZ / "modulos"
EXEMPLO = RAIZ / "demo" / "pedido_exemplo.csv"
TEM_OPENPYXL = importlib.util.find_spec("openpyxl") is not None


class MotorFalso:
    def __init__(self):
        self.chamadas = []

    def zpl_etiqueta(self, layout, campos, volume=None, tamanhos=None, opcoes=None):
        self.chamadas.append({"campos": campos, "volume": volume, "tamanhos": tamanhos})
        return f"^XA^FD{campos['pedido']} {campos['volume']}^FS^XZ\n"


class ImpressoraFalsa:
    nome = "impressora de teste"

    def __init__(self):
        self.enviados = []

    def enviar(self, zpl):
        self.enviados.append(zpl)
        return "arquivo de teste"


class _ComPasta(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.pasta = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def csv(self, texto: str, nome="p.csv", encoding="utf-8") -> Path:
        arq = self.pasta / nome
        arq.write_bytes(texto.encode(encoding))
        return arq


# ── leitura ──────────────────────────────────────────────────────────────
class TestLer(_ComPasta):
    def test_ponto_e_virgula(self):
        arq = self.csv("PEDIDO;REFERENCIA;COR;TAMANHO;EAN;QUANTIDADE\n"
                       "900001;MD001;PRETO;M;2000000000022;12\n"
                       "900001;MD001;PRETO;G;2000000000039;6\n")
        r = planilha.ler(arq)
        self.assertEqual(len(r), 2)
        self.assertEqual(set(r[0]), set(planilha.COLUNAS))
        self.assertEqual(r[0]["QUANTIDADE"], 12)
        self.assertEqual(r[0]["QTDE_ENTREGAR"], 12)       # falta → igual à quantidade
        self.assertEqual(r[1]["TAMANHO"], "G")
        self.assertEqual(r[0]["CLIENTE"], "")

    def test_virgula_com_aspas(self):
        arq = self.csv('pedido,ref,descricao,qtd,qtde entregar\n'
                       '900001,AP001,"Pastilha, dianteira",10,4\n')
        r = planilha.ler(arq)
        self.assertEqual(r[0]["DESCRICAO"], "Pastilha, dianteira")
        self.assertEqual((r[0]["QUANTIDADE"], r[0]["QTDE_ENTREGAR"]), (10, 4))

    def test_bom_utf8(self):
        arq = self.csv("\ufeffPedido;Referência;Descrição;Quantidade\n900001;MD002;Calça jeans;3\n")
        r = planilha.ler(arq)
        self.assertEqual(r[0]["PEDIDO"], "900001")
        self.assertEqual(r[0]["DESCRICAO"], "Calça jeans")

    def test_cp1252(self):
        arq = self.csv("Pedido;Cliente;Produto;Descrição;Qtde\n900001;Atena Têxtil;MD003;Moletom açaí;2\n",
                       encoding="cp1252")
        r = planilha.ler(arq)
        self.assertEqual(r[0]["CLIENTE"], "Atena Têxtil")
        self.assertEqual(r[0]["DESCRICAO"], "Moletom açaí")
        self.assertEqual(r[0]["REFERENCIA"], "MD003")

    def test_sinonimos(self):
        casos = {"Ref": "REFERENCIA", "Referência": "REFERENCIA", "PRODUTO": "REFERENCIA",
                 "Qtd": "QUANTIDADE", "Quantidade": "QUANTIDADE", " qtde ": "QUANTIDADE",
                 "Tam": "TAMANHO", "Código de barras": "EAN", "GTIN": "EAN",
                 "Pedido do cliente": "PEDIDO_CLIENTE", "OC": "PEDIDO_CLIENTE", "Un": "UNIDADE",
                 "Qtde a entregar": "QTDE_ENTREGAR", "Validade": "VALIDADE", "xyz": ""}
        for cab, col in casos.items():
            self.assertEqual(planilha.coluna_de(cab), col, cab)
        arq = self.csv("OC;Ref;Tam;Código de barras;Qtd;Lote\nAT-9;MD001;P;2000000000015;5;L1\n")
        r = planilha.ler(arq)[0]
        self.assertEqual((r["PEDIDO_CLIENTE"], r["REFERENCIA"], r["TAMANHO"], r["EAN"], r["LOTE"]),
                         ("AT-9", "MD001", "P", "2000000000015", "L1"))
        self.assertNotIn("VALIDADE", r)                    # opcional só entra se existir

    def test_linhas_vazias_e_numeros(self):
        arq = self.csv("\n;;\nREFERENCIA;QUANTIDADE;QTDE_ENTREGAR\n\nMD001;1.200;\n;;\nMD002;12,0;0\n")
        r = planilha.ler(arq)
        self.assertEqual([(x["REFERENCIA"], x["QUANTIDADE"], x["QTDE_ENTREGAR"]) for x in r],
                         [("MD001", 1200, 1200), ("MD002", 12, 0)])

    def test_referencia_pelo_ean(self):
        r = planilha.ler(self.csv("EAN;QTD\n2000000000015;3\n"))
        self.assertEqual(r[0]["REFERENCIA"], "2000000000015")

    def test_erros_por_linha(self):
        arq = self.csv("REFERENCIA;EAN;QUANTIDADE;QTDE_ENTREGAR\n"
                       "MD001;2000000000015;5;\n"      # linha 2 ok
                       "MD001;2000000000022;;\n"       # 3: vazia
                       "MD001;2000000000039;0;\n"      # 4: zero
                       "MD001;2000000000046;2,5;\n"    # 5: fração
                       "MD001;2E+12;3;\n"              # 6: notação científica
                       ";;4;\n"                        # 7: sem referência nem EAN
                       "MD001;2000000000107;abc;\n"    # 8: texto
                       "MD001;2000000000114;3;-1\n")   # 9: entregar negativo
        with self.assertRaises(ValueError) as cm:
            planilha.ler(arq)
        msg = str(cm.exception)
        for n in (3, 4, 5, 6, 7, 8, 9):
            self.assertIn(f"Linha {n}:", msg)
        self.assertNotIn("Linha 2:", msg)
        self.assertIn("7 erro(s)", msg)

    def test_cabecalho_e_formato(self):
        with self.assertRaisesRegex(ValueError, "quantidade"):
            planilha.ler(self.csv("REFERENCIA;COR\nMD001;PRETO\n"))
        with self.assertRaisesRegex(ValueError, "referência ou EAN"):
            planilha.ler(self.csv("COR;QTD\nPRETO;1\n"))
        with self.assertRaisesRegex(ValueError, "vazia"):
            planilha.ler(self.csv("\n\n"))
        with self.assertRaisesRegex(ValueError, "sem itens"):
            planilha.ler(self.csv("REF;QTD\n"))
        with self.assertRaisesRegex(ValueError, "não suportado"):
            planilha.ler(self.csv("x", nome="p.txt"))
        with self.assertRaises(FileNotFoundError):
            planilha.ler(self.pasta / "nao_existe.csv")

    def test_excel_sem_openpyxl(self):
        arq = self.pasta / "p.xlsx"
        arq.write_bytes(b"PK")
        real = builtins.__import__

        def falso(nome, *a, **k):
            if nome == "openpyxl":
                raise ImportError(nome)
            return real(nome, *a, **k)
        with mock.patch("builtins.__import__", side_effect=falso):
            with self.assertRaises(RuntimeError) as cm:
                planilha.ler(arq)
        self.assertIn("openpyxl", str(cm.exception))
        self.assertIn("CSV", str(cm.exception))

    @unittest.skipUnless(TEM_OPENPYXL, "openpyxl não instalado")
    def test_excel_real(self):
        import openpyxl
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(["Pedido", "Referência", "Cor", "Tam", "GTIN", "Qtde"])
        ws.append([900001, "MD001", "PRETO", "M", 2000000000022, 12])
        ws.append([None, None, None, None, None, None])
        ws.append([900001.0, "MD001", "PRETO", "G", "2000000000039", 6.0])
        arq = self.pasta / "p.xlsx"
        wb.save(arq)
        r = planilha.ler(arq)
        self.assertEqual([(x["PEDIDO"], x["EAN"], x["QUANTIDADE"]) for x in r],
                         [("900001", "2000000000022", 12), ("900001", "2000000000039", 6)])

    def test_modelo_e_exemplo(self):
        arq = planilha.modelo_csv(self.pasta / "sub" / "modelo")
        self.assertEqual(arq.suffix, ".csv")
        self.assertTrue(arq.read_bytes().startswith(b"\xef\xbb\xbf" + ";".join(planilha.COLUNAS).encode()))
        self.assertEqual(len(planilha.ler(arq)), 3)
        r = planilha.ler(EXEMPLO)
        self.assertTrue(8 <= len(r) <= 12)
        self.assertEqual({x["PEDIDO"] for x in r}, {"900001"})
        self.assertTrue(all(len(x["EAN"]) == 13 and x["COR"] and x["TAMANHO"] for x in r))


# ── processar_linhas ─────────────────────────────────────────────────────
def linha(ref, cor, tam, qtd, ped="900001", cliente="Atena Têxtil", ean="2000000000015", entregar=None):
    return {"PEDIDO": ped, "PEDIDO_CLIENTE": "PC-9", "CLIENTE": cliente, "REFERENCIA": ref,
            "DESCRICAO": f"Produto {ref}", "COR": cor, "TAMANHO": tam, "EAN": ean, "UNIDADE": "PC",
            "QUANTIDADE": qtd, "QTDE_ENTREGAR": qtd if entregar is None else entregar}


class TestProcessarLinhas(_ComPasta):
    def setUp(self):
        super().setUp()
        dados = self.pasta / "dados"
        self.modulos = Modulos(PASTA_MODULOS)
        self.motor, self.imp = MotorFalso(), ImpressoraFalsa()
        self.hist = Historico(dados)
        self.exp = Expedicao(None, self.modulos, Layouts(dados, self.modulos), self.hist, self.imp, motor=self.motor)

    def test_grade_atena_da_planilha(self):
        p = self.exp.processar_linhas("atena", planilha.ler(EXEMPLO))
        self.assertEqual(p["bloqueios"], [])
        self.assertEqual((p["pedido"], p["pedido_cliente"], p["cliente"], p["modulo"]),
                         ("900001", "AT-2026-9001", "Atena Têxtil", "atena"))
        self.assertEqual(p["total_pecas"], 114)
        self.assertEqual(p["tamanhos"], ["P", "M", "G", "GG"])
        self.assertTrue(all(v["total"] <= 48 for v in p["volumes"]))
        self.assertTrue(all(len({v["extra"]["referencia"]}) == 1 for v in p["volumes"]))
        self.assertEqual([v["vol"] for v in p["volumes"]], list(range(1, len(p["volumes"]) + 1)))
        self.assertIn("PRETO", [g["cor"] for g in p["volumes"][0]["grade"]])
        self.assertEqual(self.exp.processado("atena")["pedido"], "900001")
        # imprimir funciona igual ao processar()
        r = self.exp.imprimir("atena")
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["total"], len(p["volumes"]) * 2)       # atena: 2 cópias
        self.assertEqual(self.hist.carregar("atena", "900001")["pedido_cliente"], "AT-2026-9001")

    def test_itens_hefesto(self):
        linhas = [linha("AP001", "", "", 25, cliente="Hefesto Autopeças"),
                  linha("AP002", "", "", 7, cliente="Hefesto Autopeças")]
        p = self.exp.processar_linhas("hefesto", linhas)
        self.assertEqual(p["bloqueios"], [])
        self.assertEqual(p["tamanhos"], [])
        self.assertEqual([v["total"] for v in p["volumes"]], [20, 12])
        self.assertEqual(p["volumes"][1]["extra"]["referencia"], "DIVERSOS")
        self.assertEqual(p["total_pecas"], 32)

    def test_outro_cliente(self):
        linhas = [linha("AP001", "", "", 5, cliente="Hefesto Autopeças Filial Sul")]
        p = self.exp.processar_linhas("atena", linhas)
        self.assertTrue(any("outro cliente" in b and "Hefesto" in b for b in p["bloqueios"]), p["bloqueios"])
        self.assertFalse(self.exp.imprimir("atena")["ok"])
        # o cliente informado vale mais que o da planilha
        p = self.exp.processar_linhas("atena", [linha("MD001", "PRETO", "M", 5, cliente="Hefesto Autopeças")],
                                      cliente="Atena Têxtil Loja 3", pedido="900777", pedido_cliente="OC-1")
        self.assertEqual(p["bloqueios"], [])
        self.assertEqual((p["pedido"], p["pedido_cliente"], p["cliente"]), ("900777", "OC-1", "Atena Têxtil Loja 3"))
        self.assertEqual(p["itens"][0]["PEDIDO"], "900777")

    def test_cliente_desconhecido_avisa(self):
        p = self.exp.processar_linhas("atena", [linha("MD001", "PRETO", "M", 5, cliente="")])
        self.assertEqual(p["bloqueios"], [])
        self.assertTrue(any("não reconhecido" in a for a in p["avisos"]))

    def test_mais_de_um_pedido(self):
        with self.assertRaisesRegex(ValueError, "uma planilha por pedido"):
            self.exp.processar_linhas("atena", [linha("MD001", "PRETO", "M", 5),
                                                linha("MD001", "PRETO", "G", 5, ped="900002")])
        with self.assertRaisesRegex(ValueError, "pedido"):
            self.exp.processar_linhas("atena", [linha("MD001", "PRETO", "M", 5, ped="")])

    def test_chaves_minusculas_e_sem_saldo(self):
        linhas = [{k.lower(): v for k, v in linha("AL001", "", "", 10, cliente="Deméter Alimentos").items()},
                  linha("AL002", "", "", 4, cliente="Deméter Alimentos", entregar=0)]
        p = self.exp.processar_linhas("demeter", linhas)
        self.assertEqual(p["total_pecas"], 10)
        self.assertTrue(any("sem saldo" in b and "AL002" in b for b in p["bloqueios"]))

    def test_sem_itens(self):
        p = self.exp.processar_linhas("atena", [], pedido="900001")
        self.assertTrue(p["bloqueios"])


if __name__ == "__main__":
    unittest.main()
