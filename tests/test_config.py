import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from spool import config


class Config(unittest.TestCase):
    def test_sem_arquivo_usa_a_demo(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"SPOOL_CONFIG": ""}):
            c = config.carregar(Path(d) / "nao_existe.toml")
        self.assertIsNone(c.origem)
        self.assertEqual(c.banco["tipo"], "sqlite")
        self.assertTrue(c.banco["arquivo"].name.endswith("spool_demo.sqlite"))
        self.assertEqual(c.impressora["tipo"], "arquivo")
        self.assertEqual(c.impressora["pasta"], c.saida)

    def test_arquivo_com_caminhos_relativos(self):
        with tempfile.TemporaryDirectory() as d:
            toml = Path(d) / "spool.toml"
            toml.write_text('dados = "meus_dados"\n[impressora]\ntipo = "rede"\nhost = "127.0.0.1"\n', encoding="utf-8")
            c = config.carregar(toml)
            self.assertEqual(c.dados, (Path(d) / "meus_dados").resolve())
            self.assertEqual(c.impressora["tipo"], "rede")
            self.assertEqual(c.impressora["host"], "127.0.0.1")
            c.criar_pastas()
            for p in (c.layouts, c.historico, c.modelos, c.saida, c.logs):
                self.assertTrue(p.is_dir())

    def test_recusa_banco_que_nao_e_sqlite(self):
        with tempfile.TemporaryDirectory() as d:
            toml = Path(d) / "spool.toml"
            toml.write_text('[banco]\ntipo = "sqlserver"\n', encoding="utf-8")
            with self.assertRaises(ValueError):
                config.carregar(toml)


if __name__ == "__main__":
    unittest.main()
