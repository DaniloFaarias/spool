"""Destinos de impressão do ZPL: arquivo .zpl, rede (TCP 9100) e Windows (RAW)."""
import logging
import socket
import time
from pathlib import Path

log = logging.getLogger("spool")

DOCUMENTO = "Spool ZPL"          # nome do documento na fila do Windows
PORTA_PADRAO = 9100              # porta RAW das térmicas Zebra
TIMEOUT_REDE = 5                 # segundos


def _bytes(zpl) -> bytes:
    return zpl if isinstance(zpl, bytes) else str(zpl).encode("utf-8")


class ImpressoraArquivo:
    """Grava cada envio em <pasta>/AAAAMMDD-HHMMSS-<n>.zpl. Não exige impressora."""

    def __init__(self, pasta):
        self.pasta = Path(pasta)
        self.nome = "arquivo .zpl (pasta de saída)"   # sem caminho: ele traz o usuário do Windows
        self.ultimo: Path | None = None               # caminho completo do último arquivo gravado
        self._n = 0

    def enviar(self, zpl) -> str:
        self.pasta.mkdir(parents=True, exist_ok=True)
        dados, carimbo = _bytes(zpl), time.strftime("%Y%m%d-%H%M%S")
        while True:
            self._n += 1
            arq = self.pasta / f"{carimbo}-{self._n}.zpl"
            try:
                with open(arq, "xb") as f:              # nunca sobrescreve
                    f.write(dados)
                break
            except FileExistsError:
                continue
        log.info(f"impressora: {len(dados)} bytes em {arq}")
        self.ultimo = arq
        return f"{arq.name} (pasta de saída)"


class ImpressoraRede:
    """Envia o ZPL por TCP (RAW), padrão das térmicas de rede."""

    def __init__(self, host: str, porta: int = PORTA_PADRAO, timeout: float = TIMEOUT_REDE):
        if not host:
            raise ValueError("impressora de rede sem 'host'")
        self.host, self.porta, self.timeout = host, int(porta), timeout
        self.nome = f"{host}:{self.porta}"

    def enviar(self, zpl) -> str:
        dados = _bytes(zpl)
        with socket.create_connection((self.host, self.porta), timeout=self.timeout) as s:
            s.sendall(dados)
            s.shutdown(socket.SHUT_WR)
        log.info(f"impressora: {len(dados)} bytes para {self.nome}")
        return self.nome


class ImpressoraWindows:
    """Envia RAW pela fila do Windows (precisa do pywin32)."""

    def __init__(self, nome: str):
        if not nome:
            raise ValueError("impressora Windows sem 'nome'")
        self.nome = nome

    def enviar(self, zpl) -> str:
        try:
            import win32print
        except ImportError:
            raise RuntimeError("impressão no Windows precisa do pywin32 (pip install pywin32)") from None
        dados = _bytes(zpl)
        h = win32print.OpenPrinter(self.nome)
        try:
            win32print.StartDocPrinter(h, 1, (DOCUMENTO, None, "RAW"))
            try:
                win32print.StartPagePrinter(h)
                win32print.WritePrinter(h, dados)
                win32print.EndPagePrinter(h)
            finally:
                win32print.EndDocPrinter(h)
        finally:
            win32print.ClosePrinter(h)
        log.info(f"impressora: {len(dados)} bytes para '{self.nome}'")
        return self.nome


def criar(config: dict):
    """Destino a partir da configuração: {"tipo": "arquivo"|"rede"|"windows", ...}."""
    config = config or {}
    tipo = (config.get("tipo") or "arquivo").lower()
    if tipo == "arquivo":
        if not config.get("pasta"):
            raise ValueError("impressora 'arquivo' sem 'pasta'")
        return ImpressoraArquivo(config["pasta"])
    if tipo == "rede":
        return ImpressoraRede(config.get("host", ""), config.get("porta") or PORTA_PADRAO)
    if tipo == "windows":
        return ImpressoraWindows(config.get("nome", ""))
    raise ValueError(f"tipo de impressora desconhecido: '{tipo}'")
