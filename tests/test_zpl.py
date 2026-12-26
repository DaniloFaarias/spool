"""Testes do motor ZPL e do importador. Rodar: python -m unittest -v"""
import re
import unittest

from spool.zpl import importar, motor


def layout_amostra() -> dict:
    return {
        "versao": 3, "largura": 800, "altura": 560,
        "global": {"escala": 1.0, "desloc_x": 0, "desloc_y": 0},
        "elementos": [
            {"id": "e1", "tipo": "caixa", "x": 16, "y": 16, "w": 768, "h": 528, "esp": 3, "preenchido": False},
            {"id": "e2", "tipo": "linha", "x": 16, "y": 120, "w": 768, "esp": 3, "orient": "H"},
            {"id": "e3", "tipo": "texto", "x": 40, "y": 40, "fonte": 40, "larg": 40, "campo": "pedido",
             "texto": "", "fb": 400, "align": "L", "invertido": False},
            {"id": "e4", "tipo": "texto", "x": 500, "y": 40, "fonte": 30, "larg": 30, "campo": "",
             "texto": "VOLUME", "fb": 0, "align": "L", "invertido": True},
            {"id": "e5", "tipo": "barcode", "x": 40, "y": 140, "campo": "pedido", "texto": "",
             "simb": "code128", "h": 80, "modulo": 3, "legenda": True},
            {"id": "e6", "tipo": "qrcode", "x": 600, "y": 140, "campo": "", "texto": "https://exemplo",
             "mag": 4, "nivel": "M"},
            {"id": "e7", "tipo": "circulo", "x": 700, "y": 400, "d": 60, "esp": 4, "preenchido": False},
            {"id": "e8", "tipo": "tabela", "x": 35, "y": 260, "w": 730, "h_cab": 34, "h_lin": 36, "w_cor": 100,
             "w_total": 185, "f_tit": 24, "f_cab": 0, "f_cor": 30, "f_val": 32, "sep": True},
        ],
    }


def volume(n_cores: int = 1) -> dict:
    cores = ["PRETO", "BRANCO", "AZUL", "VERDE", "ROSA", "CINZA", "VINHO"]
    return {"vol": 1, "total_vol": 2, "pedido": "100001",
            "grade": [{"cor": cores[i], "fim": "", "tams": {"P": 2, "M": 3}, "tt": 5} for i in range(n_cores)],
            "total": 5 * n_cores, "extra": {}}


class TestMotor(unittest.TestCase):
    def test_amostra_comeca_e_termina(self):
        z = motor.zpl_etiqueta(layout_amostra(), {"pedido": "100001"}, volume(), ["P", "M", "G"])
        self.assertTrue(z.startswith("^XA"))
        self.assertTrue(z.rstrip().endswith("^XZ"))
        self.assertIn("^FD100001^FS", z)
        self.assertIn("^FDPRETO^FS", z)
        self.assertIn("^GC60,4,B^FS", z)
        self.assertIn("^GB768,3,3^FS", z)

    def test_api(self):
        self.assertIsInstance(motor.MOTOR_API, int)
        self.assertIsInstance(motor.MOTOR_VERSAO, str)
        self.assertEqual(set(motor.simbologias()), {"code128", "code39", "ean13", "itf"})

    def _barras(self, simb, valor):
        lay = {"versao": 3, "largura": 800, "altura": 400, "global": {"escala": 1.0, "desloc_x": 0, "desloc_y": 0},
               "elementos": [{"id": "b", "tipo": "barcode", "x": 10, "y": 10, "campo": "c", "texto": "",
                              "simb": simb, "h": 60, "modulo": 2, "legenda": False}]}
        return motor.zpl_etiqueta(lay, {"c": valor})

    def test_simbologias(self):
        casos = {"code128": ("ABC-123", "^BCN,60,N,N,N", "ABC-123"),
                 "code39": ("abc123", "^B3N,N,60,N,N", "ABC123"),
                 "ean13": ("7891234567895", "^BEN,60,N,N", "7891234567895"),
                 "itf": ("12345", "^B2N,60,N,N,N", "012345")}
        for simb, (valor, cmd, dado) in casos.items():
            with self.subTest(simb=simb):
                z = self._barras(simb, valor)
                self.assertIn("^BY2,3,60", z)
                self.assertIn(cmd, z)
                self.assertIn(f"^FD{dado}^FS", z)

    def test_code128_auto(self):
        lay = layout_amostra()
        z = motor.zpl_etiqueta(lay, {"pedido": "1"}, opcoes={"code128_auto": True})
        self.assertIn("^BCN,80,Y,N,N,A", z)

    def test_ean13_rejeita_invalido(self):
        for ruim in ("12345", "78912345678A5", "7891234567890", ""):
            with self.subTest(valor=ruim):
                self.assertEqual(motor.dados_barcode("ean13", ruim), "")
                self.assertNotIn("^BE", self._barras("ean13", ruim))
        self.assertEqual(motor.dados_barcode("ean13", "789123456789"), "789123456789")

    def test_tabela_varias_cores(self):
        z = motor.zpl_etiqueta(layout_amostra(), {"pedido": "1"}, volume(5), ["P", "M"])
        for cor in ("PRETO", "BRANCO", "AZUL", "VERDE", "ROSA"):
            self.assertIn(f"^FD{cor}^FS", z)
        self.assertEqual(z.count("^FD5^FS"), 5)              # TOTAL de cada linha
        self.assertIn("^FR^FDTOTAL^FS", z)

    def test_tabela_encolhe_e_limita(self):
        z5 = motor.zpl_etiqueta(layout_amostra(), {}, volume(5), ["P", "M"], {"max_cores": 6})
        z6 = motor.zpl_etiqueta(layout_amostra(), {}, volume(6), ["P", "M"], {"max_cores": 6})
        self.assertIn("^A0N,32,32", z5)
        self.assertIn("^A0N,26,26", z6)                      # fonte encolhe com 6 linhas
        with self.assertRaises(ValueError):
            motor.zpl_etiqueta(layout_amostra(), {}, volume(6), ["P", "M"])

    def test_tabela_coluna_fim(self):
        v = volume(2)
        v["grade"][0]["fim"] = "01"
        z = motor.zpl_etiqueta(layout_amostra(), {}, v, ["P", "M"])
        self.assertIn("^FR^FDXX^FS", z)
        self.assertIn("^FD01^FS", z)

    def test_ajuste_fonte(self):
        longo = "PEDIDO MUITO LONGO QUE NAO CABE NA CAIXA"
        z = motor.zpl_etiqueta(layout_amostra(), {"pedido": longo})
        fontes = [int(f) for f in re.findall(r"\^FO40,40\n\^A0N,(\d+),", z)]
        self.assertTrue(fontes and fontes[0] < 40)
        z = motor.zpl_etiqueta(layout_amostra(), {"pedido": longo}, opcoes={"ajuste_fonte": False})
        self.assertIn("^FO40,40\n^A0N,40,40", z)

    def test_bitmap(self):
        hexd = "F0" * 8                                      # 8x8, metade esquerda preta
        self.assertEqual(motor.redimensionar_bitmap(hexd, 8, 8, 16, 2), "FF00FF00")
        lay = {"versao": 3, "largura": 200, "altura": 200, "global": {"escala": 1.0, "desloc_x": 0, "desloc_y": 0},
               "elementos": [{"id": "i", "tipo": "imagem", "x": 5, "y": 5, "w": 16, "h": 2, "hw": 8, "hh": 8,
                              "hex": hexd}]}
        self.assertIn("^GFA,4,4,2,FF00FF00^FS", motor.zpl_etiqueta(lay, {}))

    def test_texto_seguro_e_lacre(self):
        self.assertEqual(motor.zpl_txt("a^b~c "), "a b c")
        lay = layout_amostra()
        lay["elementos"][3]["cond"] = "lacre"
        self.assertNotIn("VOLUME", motor.zpl_etiqueta(lay, {}))
        self.assertIn("VOLUME", motor.zpl_etiqueta(lay, {"obs": "com lacre"}))

    def test_erro_de_layout(self):
        with self.assertRaises(ValueError):
            motor.zpl_etiqueta({"elementos": None}, {})
        with self.assertRaises(ValueError):
            motor.zpl_etiqueta({"elementos": [{"tipo": "foguete", "x": 0, "y": 0}]}, {})
        with self.assertRaises(ValueError):
            motor.zpl_etiqueta({"elementos": [{"tipo": "texto", "texto": "x"}]}, {})

    def test_escala(self):
        lay = layout_amostra()
        lay["global"]["escala"] = 0.5
        z = motor.zpl_etiqueta(lay, {"pedido": "1"})
        self.assertIn("^LH200,140", z)
        self.assertIn("^GB384,264,2^FS", z)


class TestImportar(unittest.TestCase):
    CHAVES = {"texto": ("x", "y", "texto", "campo", "fonte", "larg", "fb", "align", "invertido"),
              "barcode": ("x", "y", "texto", "campo", "simb", "h", "modulo", "legenda"),
              "qrcode": ("x", "y", "texto", "campo", "mag", "nivel"),
              "caixa": ("x", "y", "w", "h", "esp", "preenchido"),
              "linha": ("x", "y", "w", "esp", "orient"),
              "circulo": ("x", "y", "d", "esp", "preenchido"),
              "imagem": ("x", "y", "w", "h", "hex")}

    def test_ida_e_volta(self):
        lay = layout_amostra()
        lay["elementos"] = [e for e in lay["elementos"] if e["tipo"] != "tabela"]
        lay["elementos"].append({"id": "e9", "tipo": "imagem", "x": 300, "y": 400, "w": 16, "h": 4,
                                 "hw": 16, "hh": 4, "hex": "F00F" * 4})
        lay["elementos"].append({"id": "e10", "tipo": "barcode", "x": 300, "y": 300, "campo": "",
                                 "texto": "AB12", "simb": "code39", "h": 50, "modulo": 2, "legenda": False})
        lay["elementos"].append({"id": "e11", "tipo": "linha", "x": 400, "y": 130, "w": 100, "esp": 2,
                                 "orient": "V"})
        z = motor.zpl_etiqueta(lay, {"pedido": "{pedido}"})   # {campo} volta como campo
        r = importar.importar(z)
        self.assertTrue(r["ok"], r.get("erro"))
        self.assertEqual(r["campos"], ["pedido"])
        self.assertEqual(r["layout"]["versao"], 3)
        self.assertEqual((r["layout"]["largura"], r["layout"]["altura"]), (800, 560))
        voltou = r["layout"]["elementos"]
        self.assertEqual(len(voltou), len(lay["elementos"]))
        for orig, imp in zip(lay["elementos"], voltou):
            with self.subTest(el=orig["id"]):
                self.assertEqual(imp["tipo"], orig["tipo"])
                for k in self.CHAVES[orig["tipo"]]:
                    self.assertEqual(imp[k], orig[k], k)

    def test_ignora_config_e_avisa(self):
        r = importar.importar("^XA~SD25^MD10^FO10,10^A0N,30,30^FDOLA^FS^XZ")
        self.assertTrue(r["ok"])
        self.assertIn("^MD", r["ignorados"])
        self.assertIn("~SD", r["ignorados"])
        self.assertEqual(r["layout"]["elementos"][0]["texto"], "OLA")

    def test_ft_e_fh(self):
        r = importar.importar("^XA^FT10,100^A0N,50,50^FH^FDA_41B^FS^XZ")
        el = r["layout"]["elementos"][0]
        self.assertEqual(el["texto"], "AAB")
        self.assertEqual(el["y"], 100 - round(50 * importar.TOPO_TEXTO))

    def test_varias_etiquetas(self):
        r = importar.importar("^XA^FO1,1^FDA^FS^FO1,50^FDFIXO^FS^XZ^XA^FO1,1^FDB^FS^FO1,50^FDFIXO^FS^XZ")
        self.assertEqual(r["variaveis"], ["e1"])

    def test_compressao_ascii(self):
        self.assertEqual(importar._hex_bitmap("JF,:", 2, 6), "FFFF" + "0000" * 2)

    def test_falhas(self):
        for ruim in ("", "   ", "sem zpl", "^XA^XZ"):
            with self.subTest(texto=ruim):
                r = importar.importar(ruim)
                self.assertFalse(r["ok"])
                self.assertTrue(r["erro"])


if __name__ == "__main__":
    unittest.main()
