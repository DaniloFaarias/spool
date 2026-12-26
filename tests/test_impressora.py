"""Testes de spool.impressora. Rodar: python -m unittest discover -s tests -t ."""
import re
import socket
import tempfile
import threading
import unittest
from pathlib import Path

from spool import impressora

ZPL = "^XA^FO50,50^A0N,40,40^FDCaixa 1/3 – ação^FS^XZ"


class Arquivo(unittest.TestCase):
    def test_grava_o_arquivo(self):
        with tempfile.TemporaryDirectory() as d:
            pasta = Path(d) / "saida" / "zpl"
            imp = impressora.criar({"tipo": "arquivo", "pasta": str(pasta)})
            self.assertTrue(imp.nome)
            self.assertRegex(imp.enviar(ZPL), r"^\d{8}-\d{6}-\d+\.zpl \(pasta de saída\)$")
            a = imp.ultimo
            imp.enviar(ZPL)
            b = imp.ultimo
            self.assertNotEqual(a, b)
            for arq in (a, b):
                self.assertEqual(arq.parent, pasta)
                self.assertRegex(arq.name, r"^\d{8}-\d{6}-\d+\.zpl$")
                self.assertEqual(arq.read_bytes(), ZPL.encode("utf-8"))

    def test_config_invalida(self):
        for cfg in ({"tipo": "arquivo"}, {"tipo": "rede"}, {"tipo": "windows"}, {"tipo": "fax"}):
            with self.subTest(cfg=cfg):
                with self.assertRaises(ValueError):
                    impressora.criar(cfg)


class Rede(unittest.TestCase):
    def test_envia_exatamente_os_bytes(self):
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        srv.settimeout(5)
        recebido = bytearray()

        def atender():
            con, _ = srv.accept()
            with con:
                con.settimeout(5)
                while True:
                    parte = con.recv(4096)
                    if not parte:
                        break
                    recebido.extend(parte)

        t = threading.Thread(target=atender, daemon=True)
        t.start()
        try:
            porta = srv.getsockname()[1]
            imp = impressora.criar({"tipo": "rede", "host": "127.0.0.1", "porta": porta})
            self.assertEqual(imp.enviar(ZPL), f"127.0.0.1:{porta}")
            t.join(5)
        finally:
            srv.close()
        self.assertEqual(bytes(recebido), ZPL.encode("utf-8"))

    def test_porta_padrao(self):
        self.assertEqual(impressora.criar({"tipo": "rede", "host": "10.0.0.9"}).nome, "10.0.0.9:9100")


class Windows(unittest.TestCase):
    def test_nome_e_documento(self):
        imp = impressora.criar({"tipo": "windows", "nome": "Zebra ZD220"})
        self.assertEqual(imp.nome, "Zebra ZD220")
        self.assertEqual(impressora.DOCUMENTO, "Spool ZPL")
        try:
            import win32print  # noqa: F401
        except ImportError:
            with self.assertRaisesRegex(RuntimeError, re.compile("pywin32")):
                imp.enviar(ZPL)


if __name__ == "__main__":
    unittest.main()
