"""Quantidade ajustada, volumes editados e motivo, da expedição ao histórico."""
import unittest

from tests.test_app import BaseApp
from spool.nucleo import ajustes



class BaseAjuste(BaseApp):
    def abrir(self, mid, pedido):
        r = self.chamar("exp_processar", mid=mid, pedido=pedido)
        self.assertTrue(r["ok"], r)
        return r["pedido"]

    @staticmethod
    def edicao(volumes):
        """Edição que não muda nada."""
        return [{"de": v["vol"], "linhas": [dict(g["tams"]) if g.get("tams") else g["tt"] for g in v["grade"]]}
                for v in volumes]


class TestQuantidade(BaseAjuste):
    def test_ajuste_por_item_remonta_e_desfaz(self):
        p = self.abrir("atena", "100001")
        self.assertEqual([b["id"] for b in p["bases"]], ["entregar", "original"])
        q0 = p["itens"][0]["QTDE_ENTREGAR"]
        r = self.chamar("exp_ajustar", mid="atena", pedido="100001", base="entregar", itens={"0": q0 - 1}, motivo="  falta   no picking ")
        self.assertTrue(r["ok"], r)
        n = r["pedido"]
        self.assertEqual(n["total_pecas"], p["total_pecas"] - 1)
        self.assertEqual(n["ajuste"]["motivo"], "falta no picking")
        self.assertEqual(n["itens_origem"][0]["QTDE_ENTREGAR"], q0)
        self.assertTrue(any("abaixo do saldo" in a for a in n["avisos"]))
        v = self.chamar("exp_ajustar", mid="atena", pedido="100001", base="entregar", itens={})["pedido"]
        self.assertNotIn("ajuste", v)
        self.assertEqual(v["volumes"], p["volumes"])

    def test_base_original_num_pedido_parcial(self):
        linhas = [{"PEDIDO": "9002", "CLIENTE": "ATENA", "REFERENCIA": "R1", "COR": "AZUL", "TAMANHO": t, "EAN": "789",
                   "QUANTIDADE": 10, "QTDE_ENTREGAR": s} for t, s in (("P", 4), ("M", 0))]
        self.assertEqual(self.api.expedicao.processar_linhas("atena", linhas)["total_pecas"], 4)
        n = self.chamar("exp_ajustar", mid="atena", pedido="9002", base="original")["pedido"]
        self.assertEqual((n["total_pecas"], n["bloqueios"]), (20, []))
        self.assertTrue(any("2 item(ns) acima do saldo" in a for a in n["avisos"]))

    def test_pedido_ja_entregue(self):
        """Sem saldo não há o que imprimir; pela quantidade do pedido há, com aviso e registro."""
        self.assertTrue(self.abrir("atena", "100002")["bloqueios"])
        n = self.chamar("exp_ajustar", mid="atena", pedido="100002", base="original", motivo="cliente pediu de novo")["pedido"]
        self.assertEqual((n["bloqueios"], n["total_pecas"]), ([], 84))
        self.assertTrue(self.chamar("exp_imprimir", mid="atena", pedido="100002")["ok"])
        ev = self.chamar("hist_carregar", mid="atena", pedido="100002")["doc"]["versoes"][0]["eventos"][0]
        self.assertIn("cliente pediu de novo", ev["motivo"])

    def test_bloqueio_sem_saldo_do_cliente_continua(self):
        self.assertTrue(self.abrir("demeter", "100021")["bloqueios"])
        n = self.chamar("exp_ajustar", mid="demeter", pedido="100021", base="original")["pedido"]
        self.assertTrue(any("sem saldo" in b for b in n["bloqueios"]))

    def test_recusas(self):
        self.abrir("atena", "100001")
        for dados in ({"itens": {"0": -1}}, {"itens": {"0": 1.5}}, {"itens": {"0": "x"}}, {"itens": {"999": 1}},
                      {"itens": {"0": 10 ** 9}}, {"itens": [1]}, {"base": "outra"}, {"base": "embalada"}, {"pedido": "100002"}):
            r = self.chamar("exp_ajustar", **{"mid": "atena", "pedido": "100001", **dados})
            self.assertFalse(r["ok"], dados)
        n = len(self.abrir("atena", "100001")["itens"])
        self.assertFalse(self.chamar("exp_ajustar", mid="atena", pedido="100001", itens={str(i): 0 for i in range(n)})["ok"])

    def test_ajuste_nao_tira_bloqueio(self):
        """Mexer na quantidade não pode ser um atalho para imprimir pedido bloqueado."""
        api = self.api
        linhas = [{"PEDIDO": "9001", "CLIENTE": "ATENA", "REFERENCIA": "R1", "COR": "AZUL", "TAMANHO": "M", "EAN": "", "QUANTIDADE": 5},
                  {"PEDIDO": "9001", "CLIENTE": "ATENA", "REFERENCIA": "R2", "COR": "AZUL", "TAMANHO": "M", "EAN": "789", "QUANTIDADE": 5}]
        p = api.expedicao.processar_linhas("atena", linhas, avisos=["Planilha: teste"])
        self.assertTrue(p["bloqueios"])
        n = self.chamar("exp_ajustar", mid="atena", pedido="9001", itens={"0": 0})["pedido"]
        self.assertEqual(n["bloqueios"], p["bloqueios"])
        self.assertIn("Planilha: teste", n["avisos"])
        e = self.chamar("exp_volumes", mid="atena", pedido="9001", volumes=self.edicao(n["volumes"]))["pedido"]
        self.assertEqual(e["bloqueios"], p["bloqueios"])
        self.assertFalse(self.chamar("exp_imprimir", mid="atena", pedido="9001")["ok"])

    def test_embalada_quando_a_consulta_traz(self):
        itens = [{"QUANTIDADE": 10, "QTDE_ENTREGAR": 8, "qtde_embalada": 6}, {"QUANTIDADE": 1, "QTDE_ENTREGAR": 1, "qtde_embalada": None}]
        n = ajustes.ajustar_itens(itens, "embalada", None, lambda l: int(l["QTDE_ENTREGAR"]))
        self.assertEqual([i["QTDE_ENTREGAR"] for i in n], [6, 0])
        self.assertEqual(itens[0]["QTDE_ENTREGAR"], 8)


class TestVolumes(BaseAjuste):
    def test_dividir_na_expedicao_e_imprimir(self):
        p = self.abrir("hefesto", "100011")
        ed = self.edicao(p["volumes"])
        q = ed[0]["linhas"][0]
        novo = {"de": 1, "linhas": [1] + [0] * (len(ed[0]["linhas"]) - 1)}
        ed[0]["linhas"][0] = q - 1
        n = self.chamar("exp_volumes", mid="hefesto", pedido="100011", volumes=[ed[0], novo, *ed[1:]], motivo="caixa menor")["pedido"]
        self.assertEqual(len(n["volumes"]), len(p["volumes"]) + 1)
        self.assertEqual([v["vol"] for v in n["volumes"]], list(range(1, len(n["volumes"]) + 1)))
        self.assertEqual({v["total_vol"] for v in n["volumes"]}, {len(n["volumes"])})
        self.assertEqual((n["total_pecas"], n["volumes"][1]["total"]), (p["total_pecas"], 1))
        self.assertFalse(any("somam" in a for a in n["avisos"]))
        self.assertTrue(self.chamar("exp_imprimir", mid="hefesto", pedido="100011")["ok"])
        ev = self.chamar("hist_carregar", mid="hefesto", pedido="100011")["doc"]["versoes"][0]["eventos"][0]
        self.assertEqual(ev["motivo"], "volumes editados: caixa menor")

    def test_avisa_soma_e_maximo(self):
        p = self.abrir("hefesto", "100011")
        ed = self.edicao(p["volumes"])
        ed[0]["linhas"][0] += 50
        n = self.chamar("exp_volumes", mid="hefesto", pedido="100011", volumes=ed)["pedido"]
        self.assertTrue(any("somam" in a for a in n["avisos"]))
        self.assertTrue(any("acima do máximo de 20" in a for a in n["avisos"]))

    def test_grade_por_tamanho(self):
        p = self.abrir("atena", "100001")
        ed = self.edicao(p["volumes"])
        t = next(iter(ed[0]["linhas"][0]))
        ed[0]["linhas"][0][t] = 0
        n = self.chamar("exp_volumes", mid="atena", pedido="100001", volumes=ed)["pedido"]
        self.assertLess(n["total_pecas"], p["total_pecas"])
        self.assertNotIn(t, n["volumes"][0]["grade"][0]["tams"])
        ed[0]["linhas"][0]["XYZ"] = 3
        self.assertFalse(self.chamar("exp_volumes", mid="atena", pedido="100001", volumes=ed)["ok"])

    def test_recusas(self):
        p = self.abrir("hefesto", "100011")
        for ed in (None, [], "x", [1], [{"de": 99}], [{"de": 1, "linhas": [1, 2, 3, 4, 5, 6, 7]}],
                   [{"de": 1, "linhas": [0] * len(p["volumes"][0]["grade"])}]):
            self.assertFalse(self.chamar("exp_volumes", mid="hefesto", pedido="100011", volumes=ed)["ok"], ed)
        self.assertEqual(self.api.expedicao.processado("hefesto")["volumes"], p["volumes"])

    def test_corrigir_depois_de_impresso(self):
        p = self.abrir("hefesto", "100011")
        self.chamar("exp_imprimir", mid="hefesto", pedido="100011")
        ed = self.edicao(p["volumes"])
        base = dict(mid="hefesto", pedido="100011", versao=1)
        self.assertFalse(self.chamar("hist_editar", **base, volumes=ed[1:], motivo=" ")["ok"])
        self.assertFalse(self.chamar("hist_editar", **base, volumes=ed, motivo="nada")["ok"])
        r = self.chamar("hist_editar", **base, volumes=ed[1:], motivo="volume 1 devolvido")
        self.assertTrue(r["ok"], r)
        self.assertIn("reimprima todos", r["msg"])
        vs = self.chamar("hist_carregar", mid="hefesto", pedido="100011")["doc"]["versoes"]
        self.assertEqual([len(v["volumes"]) for v in vs], [len(ed), len(ed) - 1])
        self.assertEqual((vs[1]["eventos"][0]["origem"], vs[1]["eventos"][0]["motivo"]), ("edicao", "volume 1 devolvido"))
        r = self.chamar("hist_reimprimir", mid="hefesto", pedido="100011", versao=2, volumes=[1], motivo="etiqueta rasgada")
        self.assertTrue(r["ok"], r)
        ev = self.chamar("hist_carregar", mid="hefesto", pedido="100011")["doc"]["versoes"][1]["eventos"][-1]
        self.assertEqual((ev["origem"], ev["motivo"]), ("reimpressao", "etiqueta rasgada"))


class TestLoteDoVolume(BaseAjuste):
    def test_volume_misto_nao_leva_lote_de_outro_item(self):
        p = self.abrir("demeter", "100023")
        mistos = 0
        for v in p["volumes"]:
            refs = {g["referencia"] for g in v["grade"]}
            for campo, col in (("lote", "LOTE"), ("validade", "VALIDADE")):
                reais = {str(i[col] or "") for i in p["itens"] if i["REFERENCIA"] in refs}
                esperado = reais.pop() if len(reais) == 1 else "DIVERSOS"
                self.assertEqual(v["extra"]["campos"][campo], esperado, f"volume {v['vol']}")
                mistos += esperado == "DIVERSOS"
        self.assertTrue(mistos)

    def test_dividir_volume_misto_recupera_o_lote(self):
        p = self.abrir("demeter", "100023")
        v = p["volumes"][0]
        self.assertGreater(len(v["grade"]), 1)
        ed = self.edicao(p["volumes"])
        partes = [{"de": 1, "linhas": [q if i == k else 0 for i, q in enumerate(ed[0]["linhas"])]} for k in range(len(v["grade"]))]
        n = self.chamar("exp_volumes", mid="demeter", pedido="100023", volumes=partes + ed[1:])["pedido"]
        ref = n["volumes"][0]["grade"][0]["referencia"]
        self.assertEqual(n["volumes"][0]["extra"]["referencia"], ref)
        self.assertEqual(n["volumes"][0]["extra"]["campos"]["lote"], next(i["LOTE"] for i in p["itens"] if i["REFERENCIA"] == ref))


if __name__ == "__main__":
    unittest.main()
