"""
config.py: caminhos e opções do Spool.

Ordem: valores padrão (rodam a demo sem configurar nada) ← spool.toml ← variável SPOOL_CONFIG.
Caminhos relativos no spool.toml contam a partir da pasta do próprio arquivo.

Exemplo de spool.toml:

    dados = "C:/SpoolDados"            # layouts editados, histórico, saída, logs

    [banco]
    tipo = "sqlite"                    # sqlite | nenhum (só planilha)
    arquivo = "demo/spool_demo.sqlite"
    consultas = "demo/consultas"

    [impressora]
    tipo = "arquivo"                   # arquivo | rede | windows
    # host = "zebra-expedicao"            # rede
    # porta = 9100
    # nome = "ZDesigner GC420t"        # windows
"""
import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent   # pasta do projeto (onde ficam demo/ e modulos/)


def pasta_dados_padrao() -> Path:
    base = os.environ.get("LOCALAPPDATA")
    return (Path(base) / "Spool") if base else (Path.home() / ".spool")


@dataclass
class Config:
    dados: Path
    modulos: Path
    banco: dict = field(default_factory=dict)
    impressora: dict = field(default_factory=dict)
    origem: Path | None = None      # spool.toml lido, se houver

    @property
    def layouts(self) -> Path:
        return self.dados / "layouts"

    @property
    def historico(self) -> Path:
        return self.dados / "historico"

    @property
    def modelos(self) -> Path:
        return self.dados / "modelos"

    @property
    def saida(self) -> Path:
        return self.dados / "saida"

    @property
    def logs(self) -> Path:
        return self.dados / "logs"

    def criar_pastas(self) -> None:
        for p in (self.layouts, self.historico, self.modelos, self.saida, self.logs):
            p.mkdir(parents=True, exist_ok=True)


def _caminho(valor, base: Path) -> Path:
    p = Path(os.path.expandvars(str(valor))).expanduser()
    return p if p.is_absolute() else (base / p).resolve()


def carregar(arquivo: str | Path | None = None) -> Config:
    """Lê a configuração. Sem arquivo (nem SPOOL_CONFIG, nem spool.toml na raiz), usa a demo."""
    if arquivo is None:
        arquivo = os.environ.get("SPOOL_CONFIG") or (RAIZ / "spool.toml")
    arquivo = Path(arquivo)
    bruto, base, origem = {}, RAIZ, None
    if arquivo.is_file():
        with open(arquivo, "rb") as f:
            bruto = tomllib.load(f)
        base, origem = arquivo.resolve().parent, arquivo.resolve()

    dados = _caminho(bruto["dados"], base) if bruto.get("dados") else pasta_dados_padrao()
    modulos = _caminho(bruto.get("modulos", RAIZ / "modulos"), base)

    banco = {"tipo": "sqlite", "arquivo": RAIZ / "demo" / "spool_demo.sqlite", "consultas": RAIZ / "demo" / "consultas"}
    for k, v in (bruto.get("banco") or {}).items():
        banco[k] = _caminho(v, base) if k in ("arquivo", "consultas") else v
    if banco["tipo"] not in ("sqlite", "nenhum"):
        from spool import extensoes
        if banco["tipo"] not in extensoes.drivers():
            raise ValueError(f"banco '{banco['tipo']}': a versão aberta só tem sqlite e nenhum (só planilha)")

    impressora = {"tipo": "arquivo", "pasta": dados / "saida"}
    for k, v in (bruto.get("impressora") or {}).items():
        impressora[k] = _caminho(v, base) if k == "pasta" else v

    return Config(dados=dados, modulos=modulos, banco=banco, impressora=impressora, origem=origem)
