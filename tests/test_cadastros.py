"""Cadastros do cliente: quantidade por caixa e de-para de referência e cor, da tela à etiqueta."""
from fractions import Fraction

from spool.nucleo.expedicao import montar_grade, montar_itens, ocupacao
from tests.test_app import RAIZ, BaseApp


def item(ref, cor, tam, q, **mais):
    return {"PEDIDO": "9001", "CLIENTE": "ATENA", "REFERENCIA": ref, "COR": cor, "TAMANHO": tam, "EAN": "789",
            "QUANTIDADE": q, "QTDE_ENTREGAR": q, **mais}


class Base(BaseApp):
    def salvar(self, tipo, mid="atena", antes=None, **linha):
        return self.chamar("cad_salvar", mid=mid, tipo=tipo, linha=linha, antes=antes)

    def ok(self, tipo, **k):
        r = self.salvar(tipo, **k)
        self.assertTrue(r["ok"], r)
        return r

    def montar(self, *itens, mid="atena"):
        return self.api.expedicao.processar_linhas(mid, list(itens))

    def importar(self, tipo, texto):
        arq = self.cfg.dados / "c.csv"
        arq.write_text(texto, encoding="utf-8")
        return self.chamar("cad_importar", mid="atena", tipo=tipo, caminho=str(arq))


class QuantidadePorCaixa(Base):
    def totais(self, p):
        return [v["total"] for v in p["volumes"]]

    def test_sem_cadastro_vale_o_maximo_geral(self):
        p = self.montar(item("R1", "PRETO", "M", 60))
        self.assertEqual((self.totais(p), p["avisos"], p["bloqueios"]), ([48, 12], [], []))

    def test_por_referencia_e_por_tamanho(self):
        self.ok("caixas", referencia="r1", quantidade="24")
        self.ok("caixas", referencia="R1", tamanho="gg", quantidade=10)
        self.assertEqual(self.totais(self.montar(item("R1", "PRETO", "M", 60))), [24, 24, 12])
        self.assertEqual(self.totais(self.montar(item("R1", "PRETO", "GG", 25))), [10, 10, 5])

    def test_tamanhos_misturados_somam_a_fracao_da_caixa(self):
        self.ok("caixas", referencia="R1", quantidade=24)
        self.ok("caixas", referencia="R1", tamanho="GG", quantidade=12)
        # 12 M = meia caixa; na outra metade cabem 6 GG, não 12
        self.assertEqual(self.totais(self.montar(item("R1", "PRETO", "M", 12), item("R1", "PRETO", "GG", 12))), [18, 6])

    def test_nada_se_perde_e_nenhuma_caixa_passa(self):
        caps = {"P": 7, "M": 5, "G": 3, "GG": 2}
        itens = [item(r, c, t, q) for r in ("A", "B") for c in ("X", "Y") for t, q in zip(caps, (13, 11, 8, 5))]
        lim = lambda ref, tam: caps[tam]
        vols = montar_grade(itens, 0, 5, [], lim)
        self.assertEqual(sum(v["total"] for v in vols), 4 * 37)
        self.assertLessEqual(max(ocupacao(v, lim) for v in vols), Fraction(1))

    def test_modo_itens(self):
        itens = [item("A", "", "", 6), item("B", "", "", 9)]
        self.assertEqual([v["total"] for v in montar_itens(itens, 20, lambda r, t: {"A": 12, "B": 6}[r])], [9, 6])

    def test_falta_avisa_ou_bloqueia(self):
        self.ok("caixas", referencia="R1", quantidade=24)
        p = self.montar(item("R2", "PRETO", "M", 60))
        self.assertEqual((self.totais(p), p["bloqueios"]), ([48, 12], []))
        self.assertIn("R2 M. Usei o máximo geral de 48", p["avisos"][0])
        self.assertTrue(self.chamar("cad_exigir", mid="atena", tipo="caixas", exigir=True)["ok"])
        self.assertIn("Sem quantidade por caixa: R2 M", self.montar(item("R2", "PRETO", "M", 60))["bloqueios"][0])

    def test_volume_editado_acima_da_caixa_avisa(self):
        self.ok("caixas", referencia="R1", quantidade=24)
        self.montar(item("R1", "PRETO", "M", 48))
        r = self.chamar("exp_volumes", mid="atena", pedido="9001", volumes=[{"de": 1, "linhas": [{"M": 30}]}, {"de": 2, "linhas": [{"M": 18}]}])
        self.assertTrue(any("acima da quantidade por caixa: 1." in a for a in r["pedido"]["avisos"]), r["pedido"]["avisos"])


class CoresDoCliente(Base):
    def zpl(self, mid="atena"):
        exp = self.api.expedicao
        return "".join(exp._gerar(exp.modulos.obter(mid), exp.processado(mid), exp.processado(mid)["volumes"]))

    def test_cor_do_cliente_sai_na_etiqueta_e_a_nossa_fica_na_tela(self):
        self.ok("cores", cor="preto", cor_cliente="001 BLK")
        g = self.montar(item("R1", "PRETO", "M", 5))["volumes"][0]["grade"][0]
        self.assertEqual((g["cor"], g["cor_cliente"]), ("PRETO", "001 BLK"))
        self.assertIn("001 BLK", self.zpl())
        self.assertNotIn("PRETO", self.zpl())

    def test_o_mais_especifico_vence(self):
        self.ok("cores", cor="PRETO", cor_cliente="001")
        self.ok("cores", referencia="R1", cor="PRETO", cor_cliente="999")
        self.ok("cores", referencia="R1", referencia_cliente="ART1")
        cad = self.api.cadastros.obter("atena")
        self.assertEqual(cad.do_cliente("r1", "Preto"), ("ART1", "999"))
        self.assertEqual(cad.do_cliente("R2", "PRETO"), ("", "001"))

    def test_falta_bloqueia_ate_completar(self):
        self.ok("cores", cor="PRETO", cor_cliente="001")
        p = self.montar(item("R1", "PRETO", "M", 5), item("R1", "AZUL", "M", 5), item("R1", "VERDE", "M", 0))
        self.assertEqual(len(p["bloqueios"]), 1)
        self.assertIn("R1 AZUL", p["bloqueios"][0])
        self.assertNotIn("VERDE", p["bloqueios"][0])                 # não vai sair
        self.assertFalse(self.chamar("exp_imprimir", mid="atena", pedido="9001")["ok"])
        self.chamar("cad_exigir", mid="atena", tipo="cores", exigir=False)
        p = self.montar(item("R1", "AZUL", "M", 5))
        self.assertEqual(p["bloqueios"], [])
        self.assertIn("R1 AZUL", p["avisos"][0])

    def test_campos_da_etiqueta(self):
        self.ok("cores", referencia="R1", cor="PRETO", referencia_cliente="ART1", cor_cliente="001")
        self.ok("cores", referencia="R1", cor="AZUL", referencia_cliente="ART2", cor_cliente="410")
        exp = self.api.expedicao
        def campos(*itens):
            p = self.montar(*itens)
            return exp.campos(exp.modulos.obter("atena"), p["volumes"][0], p)
        c = campos(item("R1", "PRETO", "M", 5))
        self.assertEqual((c["referencia"], c["referencia_cliente"], c["cor_cliente"]), ("R1", "ART1", "001"))
        c = campos(item("R1", "PRETO", "M", 5), item("R1", "AZUL", "M", 5))
        self.assertEqual((c["referencia_cliente"], c["cor_cliente"]), ("DIVERSOS", "DIVERSOS"))
        ids = [x["id"] for x in self.chamar("lay_carregar", mid="atena")["campos"]]
        self.assertTrue({"referencia_cliente", "cor_cliente"} <= set(ids))

    def test_reimpressao_repete_o_que_saiu(self):
        """Mudar o cadastro depois não muda a etiqueta de um volume já impresso."""
        self.ok("cores", cor="PRETO", cor_cliente="001")
        self.montar(item("R1", "PRETO", "M", 5))
        self.assertTrue(self.chamar("exp_imprimir", mid="atena", pedido="9001")["ok"])
        self.ok("cores", antes={"cor": "PRETO"}, cor="PRETO", cor_cliente="777")
        g = self.chamar("hist_carregar", mid="atena", pedido="9001")["doc"]["versoes"][0]["volumes"][0]["grade"][0]
        self.assertEqual(g["cor_cliente"], "001")

    def test_romaneio_mostra_as_duas(self):
        from spool import pdf
        self.ok("cores", cor="PRETO", cor_cliente="001")
        self.assertIn("PRETO / 001: M 5", pdf.conteudo(self.montar(item("R1", "PRETO", "M", 5)))["linhas"][0]["detalhes"][0])

    def test_cadastro_de_um_cliente_nao_vale_para_outro(self):
        self.ok("cores", cor="PRETO", cor_cliente="001")
        self.assertEqual(self.chamar("cad_carregar", mid="selene")["cores"], [])


class Tela(Base):
    def test_incluir_editar_excluir(self):
        self.ok("caixas", referencia="R1", quantidade=24)
        self.assertIn("Use Editar", self.salvar("caixas", referencia=" r1 ", quantidade=30)["erro"])
        r = self.ok("caixas", antes={"referencia": "R1"}, referencia="R1", quantidade=30)
        self.assertEqual(r["caixas"], [{"referencia": "R1", "tamanho": "", "quantidade": 30}])
        self.assertEqual(self.chamar("cad_excluir", mid="atena", tipo="caixas", linha={"referencia": "R1"})["caixas"], [])
        self.assertFalse(self.chamar("cad_excluir", mid="atena", tipo="caixas", linha={"referencia": "R1"})["ok"])

    def test_recusas(self):
        for tipo, linha in (("caixas", {"quantidade": 5}), ("caixas", {"referencia": "A", "quantidade": 0}),
                            ("caixas", {"referencia": "A", "quantidade": "1,5"}), ("caixas", {"referencia": "A" * 61, "quantidade": 1}),
                            ("cores", {"cor": "PRETO"}), ("cores", {"cor_cliente": "001"}), ("cores", {"referencia": "A", "cor_cliente": "1"}),
                            ("cores", {"cor": "PRETO", "referencia_cliente": "X"}), ("outro", {"referencia": "A"})):
            self.assertFalse(self.salvar(tipo, **linha)["ok"], (tipo, linha))
        self.assertFalse(self.chamar("cad_carregar", mid="../x")["ok"])

    def test_arquivo_estragado_impede_expedir(self):
        """Nunca vira "sem cadastro": sairia a caixa e a cor erradas."""
        self.ok("caixas", referencia="R1", quantidade=24)
        arq = self.cfg.dados / "cadastros" / "atena.json"
        for texto in ("{quebrado", "[1]", '{"caixas": [{"referencia": "R1"}]}'):
            arq.write_text(texto, encoding="utf-8")
            r = self.chamar("exp_processar", mid="atena", pedido="100001")
            self.assertFalse(r["ok"])
            self.assertIn("cadastros", r["erro"])


class Importar(Base):
    def test_inclui_atualiza_e_nao_apaga(self):
        self.ok("caixas", referencia="R1", quantidade=24)
        self.ok("caixas", referencia="R2", quantidade=10)
        r = self.importar("caixas", "Referência;Tam.;Qtd. por caixa\nR1;;30\nR3;GG;6\n;;\n")
        self.assertEqual(r["resultado"], {"novas": 1, "alteradas": 1, "iguais": 0})
        self.assertEqual([l["quantidade"] for l in r["caixas"]], [30, 10, 6])

    def test_com_erro_nada_e_gravado(self):
        r = self.importar("caixas", "REFERENCIA;CAPACIDADE\nR1;30\nR2;abc\nR1;31\n")
        self.assertFalse(r["ok"])
        self.assertIn("Linha 3", r["erro"])
        self.assertIn("Linha 4", r["erro"])
        self.assertEqual(self.chamar("cad_carregar", mid="atena")["caixas"], [])

    def test_sem_as_colunas(self):
        self.assertIn("QUANTIDADE POR CAIXA", self.importar("caixas", "REFERENCIA;X\nR1;3\n")["erro"])
        self.assertIn("COR DO CLIENTE", self.importar("cores", "REFERENCIA;COR\nR1;PRETO\n")["erro"])

    def test_exemplos_da_demonstracao(self):
        """Com as planilhas de demo/, os pedidos da Atena saem completos."""
        for tipo, nome in (("caixas", "quantidade_por_caixa.csv"), ("cores", "cores_do_cliente.csv")):
            r = self.chamar("cad_importar", mid="atena", tipo=tipo, caminho=str(RAIZ / "demo" / nome))
            self.assertTrue(r["ok"], r)
        p = self.chamar("exp_processar", mid="atena", pedido="100001")["pedido"]
        self.assertEqual(p["bloqueios"], [])
        self.assertTrue(all(g["cor_cliente"] and g["referencia_cliente"] for v in p["volumes"] for g in v["grade"]))
