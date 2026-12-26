"""Encaixe de extensões: sem pacote nada muda; com pacote, ações, eventos, interface e drivers."""
import json
import shutil
import sys
import tempfile
import types
import unittest
from pathlib import Path

from spool import config, extensoes
from spool.app import SpoolAPI
from spool.banco import SQLiteDriver

RAIZ = Path(__file__).resolve().parents[1]


def _cfg(pasta: Path, banco: dict | None = None):
    toml = pasta / "spool.toml"
    linhas = [f'dados = "{(pasta / "dados").as_posix()}"']
    if banco:
        linhas.append("[banco]")
        linhas += [f'{k} = "{v}"' for k, v in banco.items()]
    toml.write_text("\n".join(linhas), encoding="utf-8")
    return config.carregar(toml)


class _ComPacote(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.eventos = []
        pac = types.ModuleType(extensoes.PACOTE)

        def registrar(api, ext):
            ext.edicao = "completa"
            ext.acao("eco", lambda d: {"ok": True, "eco": d.get("x")})
            ext.acao("gravar_algo", lambda d: {"ok": True}, travada=True)
            ext.acao("falhar", lambda d: {"ok": False, "erro": "não"}, travada=True)
            ext.ouvir(lambda ev, d, r: self.eventos.append(ev))
            ext.ouvir(lambda ev, d, r: 1 / 0)            # ouvinte quebrado não derruba nada
            ext.interface(js="window.x=1", css=".y{}")

        db = str(RAIZ / "demo" / "spool_demo.sqlite")
        pac.registrar = registrar
        pac.drivers = lambda: {"falso": lambda b, cfg: SQLiteDriver(Path(db))}
        sys.modules[extensoes.PACOTE] = pac

    def tearDown(self):
        sys.modules.pop(extensoes.PACOTE, None)
        shutil.rmtree(self.tmp, ignore_errors=True)


class TestSemPacote(unittest.TestCase):
    def test_versao_aberta_inalterada(self):
        sys.modules.pop(extensoes.PACOTE, None)
        tmp = Path(tempfile.mkdtemp())
        try:
            api = SpoolAPI(_cfg(tmp), abrir_arquivos=False)
            try:
                r = api.hub_call("ext_ui", "{}")
                self.assertEqual((r["ok"], r["edicao"], r["js"], r["css"]), (True, "aberta", "", ""))
                self.assertFalse(api.hub_call("eco", "{}")["ok"])
                self.assertEqual(extensoes.drivers(), {})
            finally:
                api.fechar()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_banco_desconhecido_recusado(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            with self.assertRaises(ValueError):
                _cfg(tmp, {"tipo": "sqlserver"})
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class TestComPacote(_ComPacote):
    def test_acoes_eventos_interface(self):
        api = SpoolAPI(_cfg(self.tmp), abrir_arquivos=False)
        try:
            self.assertEqual(api.hub_call("eco", json.dumps({"x": 5}))["eco"], 5)
            self.assertTrue(api.hub_call("gravar_algo", "{}")["ok"])
            self.assertFalse(api.hub_call("falhar", "{}")["ok"])
            self.assertEqual(self.eventos, ["gravar_algo"])      # só ação travada que deu certo
            r = api.hub_call("ext_ui", "{}")
            self.assertEqual((r["edicao"], r["js"], r["css"]), ("completa", "window.x=1", ".y{}"))
        finally:
            api.fechar()

    def test_driver_da_extensao(self):
        cfg = _cfg(self.tmp, {"tipo": "falso"})
        api = SpoolAPI(cfg, abrir_arquivos=False)
        try:
            self.assertTrue(api.hub_call("inicio", "{}")["ok"])
        finally:
            api.fechar()

    def test_registro_quebrado_vira_versao_aberta(self):
        sys.modules[extensoes.PACOTE].registrar = lambda api, ext: 1 / 0
        api = SpoolAPI(_cfg(self.tmp), abrir_arquivos=False)
        try:
            self.assertEqual(api.hub_call("ext_ui", "{}")["edicao"], "aberta")
        finally:
            api.fechar()

    def test_ouvinte_nao_recebe_segredos(self):
        from spool.extensoes import sem_segredos
        d = {"usuario": "leitor", "senha": "x", "nova_senha": "y", "Token": "z", "porta": 1}
        self.assertEqual(sem_segredos(d), {"usuario": "leitor", "porta": 1})
        self.assertIn("senha", d)                        # a ação continua com os dados inteiros

    def test_nome_de_acao_invalido(self):
        with self.assertRaises(ValueError):
            extensoes.Extensoes().acao("Nome Ruim", lambda d: {})


if __name__ == "__main__":
    unittest.main()
