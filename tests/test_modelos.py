"""Testes dos modelos de etiqueta avulsos. Rodar: python -m unittest -v"""
import json
import tempfile
import unittest
from pathlib import Path

from spool import modelos
from spool.zpl import motor

ZPL_COLADO = """^XA^PW800^LL400
^FO20,20^GB200,80,2^FS
^FO60,45^A0N,30,30^FDLOGO^FS
^FO20,120^A0N,40,40^FD{pedido}^FS
^FO20,180^BY2^BCN,80,Y,N,N^FD{codigo}^FS
^FO20,300^A0N,30,30^FDFIXO^FS
^XZ"""


class TestModelos(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.pasta = Path(self._tmp.name) / "modelos"
        self.enviados = []

        def enviar(zpl):
            self.enviados.append(zpl)
            return "teste"

        self.hub = modelos.ModelosHub(self.pasta, enviar)

    def tearDown(self):
        self._tmp.cleanup()

    def test_logo_spool(self):
        self.assertEqual(len(modelos.LOGO_HEX), ((modelos.LOGO_HW + 7) // 8) * modelos.LOGO_HH * 2)
        logo = modelos.LAYOUT_BRANCO["elementos"][1]
        self.assertEqual(logo["nome"], "Logo Spool")
        self.assertIn("^GFA", motor.zpl_etiqueta(modelos.LAYOUT_BRANCO, {}))

    def test_criar_e_listar(self):
        r = self.hub.criar("Caixa Média", "branco", campos=["pedido", {"id": "loja", "label": "Loja"}])
        self.assertEqual(r, {"ok": True, "id": "@caixa_media"})
        self.assertTrue((self.pasta / "caixa_media.json").exists())
        lista = self.hub.listar()
        self.assertEqual(len(lista), 1)
        self.assertEqual(lista[0]["nome"], "@caixa_media")
        self.assertEqual(lista[0]["label"], "Caixa Média")
        self.assertEqual(lista[0]["recursos"]["zpl"]["campo_codigo"], "pedido")
        self.assertFalse(self.hub.criar("Caixa Média", "branco")["ok"])     # nome repetido
        self.assertFalse(self.hub.criar("  ", "branco")["ok"])

    def test_criar_de_zpl_troca_logo(self):
        r = self.hub.criar("Do ZPL", "zpl", zpl=ZPL_COLADO, mapa={"e5": "obs"})
        self.assertTrue(r["ok"], r)
        d = self.hub.chamar("@do_zpl", "carregar_layout", {})
        self.assertEqual([c["id"] for c in d["campos"]], ["pedido", "codigo", "obs"])
        els = d["layout"]["elementos"]
        self.assertEqual(d["layout"]["versao"], 3)
        self.assertIn("Logo Spool", [e["nome"] for e in els])
        self.assertNotIn("caixa", [e["tipo"] for e in els])                  # a caixa do LOGO saiu
        self.assertEqual({e["campo"] for e in els if e.get("campo")}, {"pedido", "codigo", "obs"})

    def test_importar_zpl(self):
        r = self.hub.importar_zpl(ZPL_COLADO)
        self.assertTrue(r["ok"])
        self.assertIn("LOGO trocado pelo Logo Spool.", r["avisos"])
        self.assertEqual(r["resumo"], {"imagem": 1, "texto": 2, "barcode": 1})
        self.assertFalse(self.hub.importar_zpl("")["ok"])

    def test_imprimir_com_enviar_falso(self):
        self.hub.criar("Avulsa", "zpl", zpl=ZPL_COLADO)
        r = self.hub.imprimir("@avulsa", [{"pedido": "100001", "codigo": "ABC1"},
                                          {"pedido": "100002", "codigo": "ABC2", "_copias": "3"}], copias=2)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["total"], 5)
        self.assertEqual(len(self.enviados), 1)
        texto = self.enviados[0]
        self.assertEqual(texto.count("^XA"), 5)
        self.assertEqual(texto.count("^XZ"), 5)
        self.assertEqual(texto.count("^FD100002^FS"), 3)
        self.assertIn("^FDABC1^FS", texto)
        hist = self.hub.chamar("@avulsa", "avulsa_info", {})["historico"]
        self.assertEqual(hist[0]["etiquetas"], 5)
        self.assertNotIn("quem", hist[0])

    def test_imprimir_erros(self):
        self.hub.criar("Avulsa", "branco", campos=["pedido"])
        self.assertFalse(self.hub.imprimir("@avulsa", [])["ok"])
        sem = modelos.ModelosHub(self.pasta, None)
        self.assertFalse(sem.imprimir("@avulsa", [{"pedido": "1"}])["ok"])
        self.assertFalse(sem.teste("@avulsa")["ok"])
        self.assertEqual(self.enviados, [])

    def test_teste_e_avulsa_teste_nao_registram(self):
        self.hub.criar("Avulsa", "branco", campos=["pedido"])
        self.assertTrue(self.hub.teste("@avulsa")["ok"])
        self.assertTrue(self.hub.chamar("@avulsa", "avulsa_teste", {})["ok"])
        self.assertEqual(len(self.enviados), 2)
        self.assertEqual(self.hub.chamar("@avulsa", "avulsa_info", {})["historico"], [])

    def test_salvar_restaurar_excluir(self):
        self.hub.criar("Editar", "branco", campos=["pedido"])
        lay = self.hub.chamar("@editar", "carregar_layout", {})["layout"]
        lay["elementos"].append({"tipo": "texto", "x": 10, "y": 10, "campo": "pedido", "fonte": 30})
        lay["elementos"].append({"tipo": "texto", "x": 10, "y": 50, "campo": "nao_existe", "texto": "x"})
        salvo = self.hub.chamar("@editar", "salvar_layout", {"layout": lay})
        self.assertTrue(salvo["ok"])
        self.assertEqual(salvo["layout"]["elementos"][2]["campo"], "pedido")
        self.assertEqual(salvo["layout"]["elementos"][3]["campo"], "")          # campo fora do modelo
        volta = self.hub.chamar("@editar", "restaurar_layout", {})
        self.assertEqual(len(volta["layout"]["elementos"]), 2)
        self.assertFalse(self.hub.chamar("@editar", "salvar_layout", {"layout": {"elementos": [{"tipo": "x"}]}})["ok"])
        self.assertEqual(self.hub.chamar("@editar", "excluir_modelo", {}), {"ok": True})
        self.assertEqual(self.hub.listar(), [])
        self.assertFalse(self.hub.chamar("@editar", "funcao_inexistente", {})["ok"])

    def test_copia_de_modelo_e_arquivo_so_layout(self):
        self.hub.criar("Base", "branco", campos=["pedido"])
        self.assertTrue(self.hub.criar("Copia", "modelo", base="@base")["ok"])
        self.assertFalse(self.hub.criar("Outra", "modelo", base="")["ok"])
        lay = {"versao": 3, "largura": 400, "altura": 300, "elementos": [
            {"id": "e1", "tipo": "texto", "x": 1, "y": 1, "campo": "nf", "fonte": 20}]}
        (self.pasta / "layout_solto.json").write_text(json.dumps(lay), encoding="utf-8")
        nomes = {m["nome"]: m["label"] for m in self.hub.listar()}
        self.assertEqual(nomes["@layout_solto"], "Solto")
        self.assertEqual(set(nomes), {"@base", "@copia", "@layout_solto"})

    def test_planilha_csv(self):
        arq = Path(self._tmp.name) / "lista.csv"
        arq.write_text("pedido;codigo;\n100001;ABC1;\n\n100002;ABC2;\n", encoding="utf-8")
        r = modelos.ler_planilha(arq)
        self.assertEqual(r, {"texto": "pedido\tcodigo\n100001\tABC1\n100002\tABC2", "linhas": 3})
        with self.assertRaises(ValueError):
            modelos.ler_planilha(Path(self._tmp.name) / "lista.ods")
        self.assertFalse(self.hub.chamar("@x", "avulsa_arquivo", {})["ok"])


if __name__ == "__main__":
    unittest.main()
