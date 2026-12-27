"""Ajuda na tela: seletores existem na interface e ajuda.json é lido com cuidado."""
from __future__ import annotations

import json
import re

from tests.test_app import RAIZ, BaseApp

HTML = (RAIZ / "spool" / "ui" / "index.html").read_text(encoding="utf-8")


class AjudaNaTela(BaseApp):
    def test_cada_id_da_ajuda_existe_na_interface(self):
        bloco = HTML[HTML.index("const AJUDA_TELA = {"):HTML.index("const AJD = {")]
        ids = set(re.findall(r"\['#([\w-]+)", bloco))
        self.assertGreater(len(ids), 40)
        resto = HTML.replace(bloco, "")
        self.assertEqual([i for i in sorted(ids) if f'id="{i}"' not in resto], [])

    def _json(self, texto):
        (self.cfg.dados / "ajuda.json").write_text(texto, encoding="utf-8")
        r = self.chamar("ajuda_textos")
        self.assertTrue(r["ok"])
        return r["textos"]

    def test_sem_arquivo(self):
        self.assertEqual(self.chamar("ajuda_textos"), {"ok": True, "textos": {}})

    def test_arquivo_troca_uma_tela(self):
        d = {"estoque": [["#est-termo", "Digite o código da peça."]]}
        self.assertEqual(self._json(json.dumps(d)), d)

    def test_formato_errado_e_ignorado(self):
        self.assertEqual(self._json("{quebrado"), {})
        self.assertEqual(self._json("[1]"), {})
        self.assertEqual(self._json(json.dumps({"a": [["#x"], ["#x", 3], "s", ["#ok", "bom"]], "b": "x"})), {"a": [["#ok", "bom"]]})
