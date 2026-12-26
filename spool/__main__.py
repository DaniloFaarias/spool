"""python -m spool: abre a janela (pywebview) ou, sem ela, o modo navegador.

Opções:
  --navegador        força o modo navegador (servidor local em 127.0.0.1)
  --porta N          porta do modo navegador (padrão: uma livre)
  --config ARQ.toml  configuração (senão SPOOL_CONFIG, spool.toml na raiz ou a demo)
  --sem-abrir        não abre o navegador (útil para testes e capturas)
"""
import argparse
import sys
import threading
import webbrowser

from spool import __version__, config
from spool.app import SpoolAPI, abrir_janela, criar_servidor, url_servidor


def _args(argv=None):
    p = argparse.ArgumentParser(prog="python -m spool", description="Spool: expedição e etiquetas ZPL.")
    p.add_argument("--navegador", action="store_true", help="usa o navegador em vez da janela")
    p.add_argument("--porta", type=int, default=0, help="porta local do modo navegador (0 = livre)")
    p.add_argument("--config", help="arquivo spool.toml")
    p.add_argument("--sem-abrir", action="store_true", help="não abre o navegador")
    p.add_argument("--versao", action="version", version=f"Spool {__version__}")
    return p.parse_args(argv)


def modo_navegador(api: SpoolAPI, porta: int = 0, abrir: bool = True) -> None:
    srv = criar_servidor(api, porta)
    url = url_servidor(srv)                        # leva o token da sessão (?t=)
    print(f"Spool no navegador: {url}  (Ctrl+C para sair; o endereço vale só nesta sessão)", flush=True)
    if abrir:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


def main(argv=None) -> int:
    a = _args(argv)
    try:
        cfg = config.carregar(a.config) if a.config else config.carregar()
    except (OSError, ValueError) as e:
        print(f"Configuração inválida: {e}", file=sys.stderr)
        return 2
    api = SpoolAPI(cfg)
    try:
        if not a.navegador and abrir_janela(api):
            return 0
        if not a.navegador:
            print("pywebview não instalado: abrindo no navegador.", flush=True)
        api.janela = None
        modo_navegador(api, a.porta, not a.sem_abrir)
        return 0
    finally:
        api.fechar()


if __name__ == "__main__":
    sys.exit(main())
