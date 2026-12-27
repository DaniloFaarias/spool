"""app.py: a ponte entre a interface e o núcleo.

A interface só conhece uma função, ``hub_call(action, data_json)``, que devolve sempre um dict
(nunca levanta exceção). Funciona igual na janela (pywebview) e no modo navegador, em que um
servidor local da biblioteca padrão responde ``POST /api`` em 127.0.0.1.
"""
from __future__ import annotations

import hmac
import inspect
import json
import logging
import os
import re
import secrets
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from logging.handlers import RotatingFileHandler
from pathlib import Path

from spool import __version__, config, extensoes
from spool import impressora as impressoras
from spool.banco import NUCLEO, Banco, NenhumDriver, SQLiteDriver, linhas_dict
from spool.modelos import ModelosHub
from spool.nucleo.cadastros import Cadastros
from spool.nucleo.expedicao import Expedicao
from spool.nucleo.historico import Historico
from spool.nucleo.layout import Layouts
from spool.nucleo.modulos import Modulos
from spool.zpl import motor

log = logging.getLogger("spool")

PASTA_UI = Path(__file__).resolve().parent / "ui"
RE_ACAO = re.compile(r"^[a-z_]{1,40}$")
MAX_CORPO = 20 * 1024 * 1024          # 20 MB por chamada (layout com imagem)
MAX_ESTOQUE = 200
CAMPOS_PADRAO = [                     # campos que a expedição sempre entrega à etiqueta
    {"id": "pedido", "rotulo": "Pedido"},
    {"id": "pedido_cliente", "rotulo": "Pedido do cliente"},
    {"id": "cliente", "rotulo": "Cliente"},
    {"id": "volume", "rotulo": "Volume (1/3)"},
    {"id": "vol", "rotulo": "Nº do volume"},
    {"id": "total_vol", "rotulo": "Total de volumes"},
    {"id": "total", "rotulo": "Peças no volume"},
    {"id": "referencia_cliente", "rotulo": "Referência do cliente"},
    {"id": "cor_cliente", "rotulo": "Cor do cliente"},
]
# ações que alteram expedição, histórico, layouts ou modelos: uma de cada vez (self._lock)
ACOES_TRAVADAS = frozenset({
    "exp_processar", "exp_planilha", "exp_ajustar", "exp_volumes", "exp_imprimir", "exp_romaneio",
    "hist_reimprimir", "hist_editar",
    "hist_apagar_versao", "hist_apagar_pedido", "lay_salvar", "lay_restaurar", "lay_desfazer",
    "mod_chamar", "mod_criar", "cad_salvar", "cad_excluir", "cad_exigir", "cad_importar",
})
# ações em que impressora, planilha ou disco falham de modo esperado (RuntimeError, OSError, pywintypes)
ACOES_ES = {
    "exp_planilha": "Não foi possível ler a planilha",
    "exp_imprimir": "Não foi possível imprimir",
    "hist_reimprimir": "Não foi possível reimprimir",
    "exp_romaneio": "Não foi possível gerar o romaneio",
    "lay_teste": "Não foi possível imprimir o teste",
    "mod_chamar": "Não foi possível concluir",
    "cad_salvar": "Não foi possível gravar o cadastro",
    "cad_excluir": "Não foi possível gravar o cadastro",
    "cad_exigir": "Não foi possível gravar o cadastro",
    "cad_importar": "Não foi possível importar",
}
# cabeçalhos do modo navegador: nada de moldura (clickjacking); a página tem CSS e JS embutidos
CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
       "img-src 'self' data: blob:; connect-src 'self'; object-src 'none'; base-uri 'none'; "
       "form-action 'none'; frame-ancestors 'none'")
CAB_TOKEN = "X-Spool-Token"


class ErroAmigavel(Exception):
    """Erro com mensagem pronta para a tela."""


def _texto(v, maximo=200) -> str:
    return str(v if v is not None else "").strip()[:maximo]


def caminho_tela(caminho) -> str:
    """Caminho para mostrar na tela: o começo do perfil do usuário vira %LOCALAPPDATA%/%USERPROFILE%."""
    texto = str(Path(caminho))
    alvo = os.path.normcase(texto)
    for var, nome in (("LOCALAPPDATA", "%LOCALAPPDATA%"), ("APPDATA", "%APPDATA%"),
                      ("USERPROFILE", "%USERPROFILE%"), ("HOME", "~")):
        base = os.environ.get(var)
        if not base:
            continue
        base = str(Path(base))
        nb = os.path.normcase(base).rstrip("\\/")
        if alvo == nb or alvo.startswith(nb + os.sep):
            return nome + texto[len(nb):]
    return texto


def _erro_esperado(e: Exception) -> str | None:
    """Mensagem curta de RuntimeError, OSError ou pywintypes.error (impressora do Windows); senão None."""
    if type(e).__module__ == "pywintypes":
        a = getattr(e, "args", ())
        return str(a[2] if len(a) >= 3 else (a[-1] if a else e))
    if isinstance(e, OSError):
        return str(e.strerror or e)               # strerror: sem o caminho do arquivo
    if isinstance(e, RuntimeError):
        return str(e)
    return None


def _json_seguro(dados):
    """Só tipos JSON (datas, Decimal, Path viram texto)."""
    return json.loads(json.dumps(dados, ensure_ascii=False, default=str))


# ── log ──────────────────────────────────────────────────────────────────
def ligar_log(pasta: Path) -> logging.Handler | None:
    """Log rotativo em <pasta>/spool.log (1 MB × 3). Devolve o handler para poder desligar."""
    try:
        pasta.mkdir(parents=True, exist_ok=True)
        h = RotatingFileHandler(pasta / "spool.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    except OSError:
        return None
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(h)
    if log.level == logging.NOTSET or log.level > logging.INFO:
        log.setLevel(logging.INFO)
    return h


# ── API ──────────────────────────────────────────────────────────────────
class SpoolAPI:
    """Monta o núcleo a partir da configuração e atende a interface.

    abrir_arquivos: abre PDF/pasta no Windows (os testes desligam).
    """

    def __init__(self, cfg: config.Config | None = None, abrir_arquivos: bool = True):
        self.cfg = cfg or config.carregar()
        self.cfg.criar_pastas()
        self._log = ligar_log(self.cfg.logs)
        self.janela = None                         # janela pywebview, quando houver
        self.abrir_arquivos = abrir_arquivos and os.name == "nt"
        self._empresa = None
        self._lock = threading.Lock()

        b = self.cfg.banco
        if b["tipo"] == "sqlite":
            driver = SQLiteDriver(Path(b["arquivo"]))
        elif b["tipo"] == "nenhum":                  # só planilha
            driver = NenhumDriver()
        else:                                        # driver de uma extensão (versão completa)
            driver = extensoes.drivers()[b["tipo"]](b, self.cfg)
        self.banco = Banco(Path(b["consultas"]), driver)
        self.modulos = Modulos(self.cfg.modulos)
        self.layouts = Layouts(self.cfg.dados, self.modulos, simbologias=tuple(motor.simbologias()))
        self.historico = Historico(self.cfg.dados)
        self.cadastros = Cadastros(self.cfg.dados)
        self.erro_impressora = ""
        try:
            self.impressora = impressoras.criar(self.cfg.impressora)
        except (ValueError, OSError) as e:
            self.impressora, self.erro_impressora = None, str(e)
            log.warning(f"impressora não configurada: {e}")
        enviar = self.impressora.enviar if self.impressora is not None else None
        self.modelos = ModelosHub(self.cfg.modelos, enviar)
        self.expedicao = Expedicao(self.banco, self.modulos, self.layouts, self.historico, self.impressora, motor,
                                   self.cadastros)
        self.ext = extensoes.carregar(self)
        log.info(f"Spool {__version__} iniciado (dados em {self.cfg.dados})")

    def fechar(self):
        """Solta o arquivo de log (testes e saída do programa)."""
        if self._log is not None:
            log.removeHandler(self._log)
            self._log.close()
            self._log = None

    # ── a única função exposta ───────────────────────────────────────────
    def hub_call(self, action: str, data_json: str = "{}") -> dict:
        acao = str(action or "")
        try:
            if not RE_ACAO.match(acao):
                return {"ok": False, "erro": "Ação inválida."}
            f = getattr(self, "_a_" + acao, None) or self.ext.acoes.get(acao)
            if f is None:
                return {"ok": False, "erro": f"Ação desconhecida: {acao}."}
            if isinstance(data_json, dict):
                dados = data_json
            else:
                try:
                    dados = json.loads(data_json or "{}")
                except (TypeError, ValueError):
                    return {"ok": False, "erro": "Dados inválidos (JSON)."}
            if not isinstance(dados, dict):
                return {"ok": False, "erro": "Dados inválidos: esperado um objeto."}
            travada = acao in ACOES_TRAVADAS or acao in self.ext.travadas
            if travada:
                with self._lock:
                    r = f(dados)
            else:
                r = f(dados)
            if not isinstance(r, dict):
                r = {"ok": True, "dados": r}
            r.setdefault("ok", True)
            if travada and r.get("ok") and self.ext.ouvintes:
                self.ext.avisar(acao, extensoes.sem_segredos(dados), r)
            return _json_seguro(r)
        except ErroAmigavel as e:
            return {"ok": False, "erro": str(e)}
        except (KeyError, LookupError) as e:
            return {"ok": False, "erro": str(e).strip("'\"") or "Não encontrado."}
        except (ValueError, PermissionError, TimeoutError, FileNotFoundError) as e:
            return {"ok": False, "erro": str(e)}
        except Exception as e:                                  # nunca derruba a interface
            texto = _erro_esperado(e) if acao in ACOES_ES else None
            if texto is not None:
                log.warning(f"hub_call {acao}: {type(e).__name__}: {e}")
                if acao in ("exp_planilha", "cad_importar") and isinstance(e, RuntimeError):
                    return {"ok": False, "erro": texto}         # já vem pronta (ex.: falta o openpyxl)
                return {"ok": False, "erro": f"{ACOES_ES[acao]}: {texto}"}
            log.exception(f"hub_call {acao}: erro inesperado")
            return {"ok": False, "erro": f"Erro inesperado ({type(e).__name__}): {e}"}

    # ── apoio ────────────────────────────────────────────────────────────
    def _mid(self, d: dict) -> str:
        mid = _texto(d.get("mid") or d.get("modulo"), 41)
        if not mid:
            raise ErroAmigavel("Escolha o cliente.")
        return mid

    def _modulo(self, d: dict):
        try:
            return self.modulos.obter(self._mid(d))
        except KeyError:
            raise ErroAmigavel("Cliente (módulo) não encontrado.") from None

    def _label(self, mid: str) -> str:
        try:
            return self.modulos.obter(mid).meta["label"]
        except (KeyError, ValueError):
            return mid

    def _abrir(self, caminho: Path) -> bool:
        if not self.abrir_arquivos:
            return False
        try:
            os.startfile(str(caminho))              # type: ignore[attr-defined]  (só Windows)
            return True
        except (OSError, AttributeError) as e:
            log.warning(f"não abri {caminho}: {e}")
            return False

    def empresa(self) -> dict:
        """Empresa da demonstração: consulta hub/empresa se existir; senão a tabela empresa."""
        if self._empresa is not None:
            return self._empresa
        emp = {"nome": "", "cidade": "", "uf": ""}
        try:
            if "hub/empresa" in self.banco.nomes():
                linhas = linhas_dict(self.banco.consultar(NUCLEO, "hub/empresa"))
            else:
                cols, rows = self.banco.driver.executar("SELECT nome, cidade, uf FROM empresa LIMIT 1", [], 5)
                linhas = [dict(zip([c.upper() for c in cols], r)) for r in rows]
            if linhas:
                l = {str(k).upper(): v for k, v in linhas[0].items()}
                emp = {"nome": _texto(l.get("NOME"), 80), "cidade": _texto(l.get("CIDADE"), 60),
                       "uf": _texto(l.get("UF"), 4)}
        except Exception as e:                      # banco sem a tabela: segue sem nome
            log.info(f"empresa não lida do banco: {e}")
        self._empresa = emp
        return emp

    def _info_impressora(self) -> dict:
        imp = self.impressora
        tipo = str((self.cfg.impressora or {}).get("tipo") or "arquivo")
        if imp is None:
            return {"ok": False, "tipo": tipo, "nome": "Sem impressora", "erro": self.erro_impressora}
        # nome amigável: o caminho da pasta de saída (que traz o usuário do Windows) não vai para a tela
        nome = {"arquivo": "Arquivo .zpl (pasta de saída)"}.get(tipo) or str(getattr(imp, "nome", tipo))
        return {"ok": True, "tipo": tipo, "nome": nome}

    @staticmethod
    def _resumo_modulo(m: dict) -> dict:
        return {
            "id": m["id"], "label": m["label"], "grupo": m["grupo"], "sub": m["sub"], "icon": m["icon"],
            "icon_bg": m["icon_bg"], "icon_color": m["icon_color"], "accent": m["accent"],
            "version": m["version"], "disponivel": m["disponivel"], "recursos": m["recursos"],
            "copias": m["copias"], "modo": m["volumes"]["modo"],
            "max_por_volume": m["volumes"]["max_por_volume"],
            "max_cores": int((m.get("zpl") or {}).get("max_cores") or 5),
            "campos": [{"id": c["id"], "rotulo": c["rotulo"]} for c in m["campos"]],
            "bloqueios": [b["tipo"] for b in m["bloqueios"]],
        }

    @staticmethod
    def _tem(nome: str) -> bool:
        """Parte opcional do programa presente (planilha, pdf)."""
        import importlib.util
        try:
            return importlib.util.find_spec(nome) is not None
        except (ImportError, ValueError):
            return False

    # ── início ───────────────────────────────────────────────────────────
    def _a_ext_ui(self, d):
        """Interface extra das extensões (vazia na versão aberta)."""
        return {"ok": True, "edicao": self.ext.edicao, "js": "\n".join(self.ext.js), "css": "\n".join(self.ext.css)}

    def _a_ajuda_textos(self, d):
        """<dados>/ajuda.json: {tela: [[seletor, texto], ...]} troca os textos da ajuda na tela. Opcional."""
        arq = self.cfg.dados / "ajuda.json"
        if not arq.is_file():
            return {"ok": True, "textos": {}}
        try:
            bruto = json.loads(arq.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as e:
            log.warning(f"ajuda.json ilegível ({type(e).__name__}); usando os textos do programa")
            return {"ok": True, "textos": {}}
        textos = {}
        for tela, itens in (bruto.items() if isinstance(bruto, dict) else ()):
            bons = [[i[0][:200], i[1][:400]] for i in (itens if isinstance(itens, list) else [])
                    if isinstance(i, list) and len(i) == 2 and all(isinstance(x, str) and x.strip() for x in i)]
            if bons:
                textos[str(tela)[:40]] = bons[:30]
            if not isinstance(itens, list) or len(bons) != len(itens):
                log.warning(f"ajuda.json: '{str(tela)[:40]}' tem item fora do formato [seletor, texto]")
        return {"ok": True, "textos": textos}

    def _a_inicio(self, d):
        mods = [self._resumo_modulo(m) for m in self.modulos.listar()]
        return {"ok": True, "versao": __version__, "motor": motor.MOTOR_VERSAO,
                "empresa": self.empresa(), "modulos": mods, "erros_modulos": dict(self.modulos.erros),
                "modelos": self.modelos.listar(), "impressora": self._info_impressora(),
                "simbologias": motor.simbologias(), "janela": self.janela is not None,
                "recursos": {"planilha": self._tem("spool.planilha"), "pdf": self._tem("spool.pdf")},
                "sem_banco": self.cfg.banco["tipo"] == "nenhum", "planilha": self.expedicao.planilha_aberta(),
                "dados": caminho_tela(self.cfg.dados)}

    # ── expedição ────────────────────────────────────────────────────────
    def _a_exp_identificar(self, d):
        return self.expedicao.identificar(d.get("pedidos") or "")

    def _a_exp_buscar(self, d):
        return self.expedicao.buscar(self._mid(d), d.get("pedidos") or "")

    def _a_exp_processar(self, d):
        mod = self._modulo(d)
        pedido = _texto(d.get("pedido"), 40)
        if not pedido:
            raise ErroAmigavel("Informe o pedido.")
        return {"ok": True, "pedido": self.expedicao.processar(mod.id, pedido)}

    def _a_exp_planilha(self, d):
        """Abre a planilha: vários pedidos, de vários clientes; cada um vai para a fila do seu cliente."""
        caminho = _texto(d.get("caminho"), 1000).strip('"')
        if not caminho:
            raise ErroAmigavel("Informe o caminho da planilha.")
        if not Path(caminho).is_file():
            raise ErroAmigavel(f"Arquivo não encontrado: {caminho}")
        try:
            from spool import planilha
        except ImportError:
            raise ErroAmigavel("A leitura de planilha não está disponível nesta instalação.") from None
        return self.expedicao.abrir_planilha(planilha.ler_pedidos(caminho), Path(caminho).name)

    def _a_exp_planilha_fechar(self, d):
        self.expedicao.fechar_planilha()
        return {"ok": True}

    def _a_exp_ajustar(self, d):
        """Outra base de quantidade e/ou quantidade por item; o pedido é remontado sem ir ao banco."""
        mod = self._modulo(d)
        return {"ok": True, "pedido": self.expedicao.ajustar(
            mod.id, _texto(d.get("pedido"), 40), _texto(d.get("base"), 20), d.get("itens"), d.get("motivo"))}

    def _a_exp_volumes(self, d):
        mod = self._modulo(d)
        return {"ok": True, "pedido": self.expedicao.editar_volumes(
            mod.id, _texto(d.get("pedido"), 40), d.get("volumes"), d.get("motivo"))}

    def _conferir_pedido(self, mid: str, d: dict, proc: dict | None) -> str:
        """O pedido da tela (d["pedido"]) tem de ser o processado agora (duas abas, outro pedido no meio)."""
        pedido = _texto(d.get("pedido"), 40)
        if pedido and proc and str(proc.get("pedido")) != pedido:
            raise ErroAmigavel(f"O pedido {pedido} não é o processado agora neste cliente "
                               f"({proc.get('pedido')}): processe-o de novo antes de continuar.")
        return pedido

    def _a_exp_imprimir(self, d):
        vols = d.get("volumes")
        if vols is not None and not isinstance(vols, list):
            raise ErroAmigavel("Volumes inválidos.")
        mid = self._mid(d)
        pedido = self._conferir_pedido(mid, d, self.expedicao.processado(mid))
        try:                                         # o núcleo confere de novo se souber
            com_pedido = pedido and "pedido" in inspect.signature(self.expedicao.imprimir).parameters
        except (TypeError, ValueError):
            com_pedido = False
        if com_pedido:
            return self.expedicao.imprimir(mid, vols, pedido=pedido)
        return self.expedicao.imprimir(mid, vols)

    def _a_exp_romaneio(self, d):
        mod = self._modulo(d)
        proc = self.expedicao.processado(mod.id)
        if not proc:
            raise ErroAmigavel("Processe um pedido antes de gerar o romaneio.")
        pedido = self._conferir_pedido(mod.id, d, proc)
        if pedido and hasattr(self.expedicao, "conferir_atual"):
            proc = self.expedicao.conferir_atual(mod.id, pedido)     # ValueError se outro pedido
        try:
            from spool import pdf
            romaneio = pdf.romaneio
        except (ImportError, AttributeError):
            raise ErroAmigavel("O romaneio ainda não está disponível nesta instalação.") from None
        arq = Path(romaneio(proc, self.cfg.saida, empresa=self.empresa().get("nome", "")))
        aberto = self._abrir(arq)
        log.info(f"romaneio {mod.id}/{proc['pedido']}: {arq}")
        # só o nome do arquivo: o caminho traz o usuário do Windows
        return {"ok": True, "arquivo": arq.name, "aberto": aberto,
                "msg": f"Romaneio gerado: {arq.name}" + ("" if aberto else " (na pasta de saída)")}

    def _a_abrir_saida(self, d):
        pasta = caminho_tela(self.cfg.saida)
        if not self._abrir(self.cfg.saida):
            return {"ok": False, "erro": f"Abra a pasta manualmente: {pasta}", "pasta": pasta}
        return {"ok": True, "pasta": pasta}

    # ── layouts ──────────────────────────────────────────────────────────
    @staticmethod
    def _e_modelo(mid: str) -> bool:
        return mid.startswith("@")

    def _amostra(self, mod) -> tuple[dict, dict, dict]:
        """Pedido, volume e campos de amostra do módulo (os mesmos da etiqueta de teste)."""
        pedido, volume = Expedicao.amostra(mod.meta)
        campos = self.expedicao.campos(mod, volume, pedido)
        return pedido, volume, campos

    def _layout_modelo(self, mid: str) -> dict:
        r = self.modelos.chamar(mid, "carregar_layout", {})
        if "layout" not in r:
            raise ErroAmigavel(r.get("erro") or "Modelo não encontrado.")
        campos = [{"id": c["id"], "rotulo": c.get("label") or c["id"]} for c in r.get("campos") or []]
        return {"ok": True, "mid": mid, "modelo": True, "layout": r["layout"], "campos": campos,
                "amostra": r.get("amostra") or {}, "volume": None, "tamanhos": [], "editado": True,
                "modo": "unico", "max_cores": 5, "simbologias": motor.simbologias()}

    def _a_lay_carregar(self, d):
        mid = self._mid(d)
        if self._e_modelo(mid):
            return self._layout_modelo(mid)
        mod = self._modulo(d)
        pedido, volume, amostra = self._amostra(mod)
        ids = {c["id"] for c in CAMPOS_PADRAO}
        campos = list(CAMPOS_PADRAO) + [{"id": c["id"], "rotulo": c["rotulo"]} for c in mod.meta["campos"]
                                        if c["id"] not in ids]
        return {"ok": True, "mid": mod.id, "modelo": False, "layout": self.layouts.carregar(mod.id),
                "editado": self.layouts.editado(mod.id), "campos": campos, "amostra": amostra,
                "volume": volume, "tamanhos": pedido["tamanhos"], "modo": mod.meta["volumes"]["modo"],
                "max_cores": int(mod.meta["zpl"].get("max_cores") or 5), "simbologias": motor.simbologias()}

    def _a_lay_salvar(self, d):
        mid = self._mid(d)
        if not isinstance(d.get("layout"), dict):
            raise ErroAmigavel("Layout inválido.")
        if self._e_modelo(mid):
            r = self.modelos.chamar(mid, "salvar_layout", {"layout": d["layout"]})
            return {**r, "msg": "Layout do modelo salvo."} if r.get("ok") else r
        mod = self._modulo(d)
        lay = self.layouts.salvar(mod.id, d["layout"])
        return {"ok": True, "layout": lay, "editado": True, "msg": f"Layout de {mod.meta['label']} salvo."}

    def _a_lay_restaurar(self, d):
        mid = self._mid(d)
        if self._e_modelo(mid):
            r = self.modelos.chamar(mid, "restaurar_layout", {})
            return {**r, "msg": "Modelo voltou ao layout original."} if r.get("ok") else r
        mod = self._modulo(d)
        lay = self.layouts.restaurar(mod.id)
        return {"ok": True, "layout": lay, "editado": False,
                "msg": "Layout padrão restaurado. O editado ficou guardado (Desfazer traz de volta)."}

    def _a_lay_desfazer(self, d):
        mid = self._mid(d)
        if self._e_modelo(mid):
            raise ErroAmigavel("Modelos avulsos não guardam o layout anterior; use Restaurar.")
        mod = self._modulo(d)
        try:
            lay = self.layouts.desfazer(mod.id)
        except LookupError:
            raise ErroAmigavel("Não há layout anterior salvo.") from None
        return {"ok": True, "layout": lay, "editado": True, "msg": "Voltou ao layout salvo anterior."}

    def _a_lay_teste(self, d):
        mid = self._mid(d)
        lay = d.get("layout")
        if self._e_modelo(mid):
            try:
                return self.modelos.teste(mid, lay if isinstance(lay, dict) else None)
            except ValueError as e:
                return {"ok": False, "erro": str(e)}
        mod = self._modulo(d)
        r = self.expedicao.teste(mod.id, lay if isinstance(lay, dict) else None)
        r.pop("zpl", None)
        return r

    def _a_lay_previa(self, d):
        """ZPL da etiqueta de amostra (layout informado ou o atual), sem imprimir."""
        mid = self._mid(d)
        lay = d.get("layout")
        if self._e_modelo(mid):
            info = self._layout_modelo(mid)
            if isinstance(lay, dict):
                from spool.modelos import validar_layout as validar_modelo
                lay = validar_modelo(lay, {c["id"] for c in info["campos"]})
            else:
                lay = info["layout"]
            return {"ok": True, "zpl": motor.zpl_etiqueta(lay, info["amostra"], None, [], {})}
        mod = self._modulo(d)
        lay = self.layouts.validar(lay) if isinstance(lay, dict) else self.layouts.carregar(mod.id)
        pedido, volume, campos = self._amostra(mod)
        tamanhos = (volume.get("extra") or {}).get("tamanhos") or pedido.get("tamanhos") or []
        zpl = motor.zpl_etiqueta(lay, campos, volume, list(tamanhos), dict(mod.meta["zpl"]))
        return {"ok": True, "zpl": zpl}

    # ── histórico / reposição ────────────────────────────────────────────
    def _a_hist_listar(self, d):
        mod = self._modulo(d)
        return {"ok": True, "pedidos": self.historico.listar(mod.id)}

    def _a_hist_carregar(self, d):
        mod = self._modulo(d)
        pedido = _texto(d.get("pedido"), 80)
        doc = self.historico.carregar(mod.id, pedido)
        return {"ok": True, "doc": doc, "label": mod.meta["label"], "max_cores": int(mod.meta["zpl"].get("max_cores") or 5)}

    def _a_hist_buscar(self, d):
        achados = self.historico.buscar(d.get("termo"))
        for a in achados:
            a["label"] = self._label(a["modulo"])
        return {"ok": True, "achados": achados, "total": len(achados)}

    def _a_hist_reimprimir(self, d):
        mod = self._modulo(d)
        vols = d.get("volumes")
        if vols is not None and not isinstance(vols, list):
            raise ErroAmigavel("Volumes inválidos.")
        versao = d.get("versao")
        return self.expedicao.reimprimir(mod.id, _texto(d.get("pedido"), 80),
                                         None if versao in (None, "") else int(versao), vols, d.get("copias") or 1, d.get("motivo") or "")

    def _a_hist_editar(self, d):
        mod = self._modulo(d)
        versao = d.get("versao")
        return self.expedicao.editar_historico(mod.id, _texto(d.get("pedido"), 80),
                                               None if versao in (None, "") else int(versao),
                                               d.get("volumes"), d.get("motivo"))

    def _a_hist_apagar_versao(self, d):
        mod = self._modulo(d)
        if d.get("versao") in (None, ""):
            raise ErroAmigavel("Informe a versão.")
        return self.historico.apagar_versao(mod.id, _texto(d.get("pedido"), 80), int(d["versao"]))

    def _a_hist_apagar_pedido(self, d):
        mod = self._modulo(d)
        return self.historico.apagar_pedido(mod.id, _texto(d.get("pedido"), 80))

    # ── cadastros do cliente ─────────────────────────────────────────────
    def _a_cad_carregar(self, d):
        return {"ok": True, **self.cadastros.carregar(self._modulo(d).id)}

    def _a_cad_salvar(self, d):
        return {"ok": True, **self.cadastros.salvar(self._modulo(d).id, d.get("tipo"), d.get("linha"), d.get("antes"))}

    def _a_cad_excluir(self, d):
        return {"ok": True, **self.cadastros.excluir(self._modulo(d).id, d.get("tipo"), d.get("linha"))}

    def _a_cad_exigir(self, d):
        return {"ok": True, **self.cadastros.exigir(self._modulo(d).id, d.get("tipo"), d.get("exigir"))}

    def _a_cad_importar(self, d):
        """Planilha → cadastro: inclui e atualiza linhas, nunca apaga. Com erro, nada é gravado."""
        mod = self._modulo(d)
        caminho = _texto(d.get("caminho"), 1000).strip('"')
        if not caminho:
            raise ErroAmigavel("Informe o caminho da planilha.")
        if not Path(caminho).is_file():
            raise ErroAmigavel(f"Arquivo não encontrado: {caminho}")
        try:
            from spool import planilha
        except ImportError:
            raise ErroAmigavel("A leitura de planilha não está disponível nesta instalação.") from None
        dados, n = self.cadastros.importar(mod.id, d.get("tipo"), planilha.ler_cadastro(caminho, d.get("tipo")))
        return {"ok": True, **dados, "resultado": n}

    # ── estoque ──────────────────────────────────────────────────────────
    def _a_estoque(self, d):
        termo = re.sub(r"\s+", " ", _texto(d.get("termo"), 40))
        if len(termo) < 2:
            raise ErroAmigavel("Digite pelo menos 2 letras da referência ou da descrição.")
        esc = termo.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        padrao = f"%{esc}%"
        linhas = linhas_dict(self.banco.consultar(NUCLEO, "hub/estoque_busca", (padrao, padrao)))
        itens = [{k.lower(): v for k, v in l.items()} for l in linhas]
        return {"ok": True, "itens": itens, "limite": len(itens) >= MAX_ESTOQUE}

    def _a_estoque_lotes(self, d):
        ref = _texto(d.get("referencia"), 60)
        if not ref:
            raise ErroAmigavel("Informe a referência.")
        linhas = linhas_dict(self.banco.consultar(NUCLEO, "hub/estoque_lotes", (ref,)))
        lotes = [{k.lower(): v for k, v in l.items()} for l in linhas]
        return {"ok": True, "referencia": ref, "lotes": lotes,
                "total": sum(int(l.get("qtde") or 0) for l in lotes)}

    # ── modelos avulsos ──────────────────────────────────────────────────
    def _a_mod_listar(self, d):
        return {"ok": True, "modelos": self.modelos.listar()}

    def _a_mod_chamar(self, d):
        funcao = _texto(d.get("funcao"), 40)
        payload = d.get("payload") if isinstance(d.get("payload"), dict) else {}
        r = self.modelos.chamar(self._mid(d), funcao, payload)
        if isinstance(r, dict) and "ok" not in r:
            r = {"ok": True, **r}
        return r

    def _a_mod_importar_zpl(self, d):
        return self.modelos.importar_zpl(str(d.get("zpl") or d.get("texto") or ""))

    def _a_mod_criar(self, d):
        campos = d.get("campos")
        if isinstance(campos, str):
            campos = [c.strip() for c in campos.split(",") if c.strip()]
        mapa = d.get("mapa") if isinstance(d.get("mapa"), dict) else None
        return self.modelos.criar(_texto(d.get("nome"), 60), _texto(d.get("origem"), 20) or "branco",
                                  _texto(d.get("base"), 60), str(d.get("zpl") or ""), campos, mapa)

    # ── arquivo ──────────────────────────────────────────────────────────
    def _a_escolher_arquivo(self, d):
        if self.janela is None:
            return {"ok": False, "navegador": True,
                    "erro": "No modo navegador não há seletor de arquivo: digite o caminho completo."}
        import webview                                   # só existe no modo janela
        tipos = d.get("tipos") or ["Planilhas (*.xlsx;*.xlsm;*.csv)", "Todos os arquivos (*.*)"]
        modo = getattr(getattr(webview, "FileDialog", None), "OPEN", None)
        if modo is None:
            modo = getattr(webview, "OPEN_DIALOG", 10)
        r = self.janela.create_file_dialog(modo, allow_multiple=False, file_types=tuple(str(t) for t in tipos))
        if not r:
            return {"ok": False, "cancelado": True, "erro": "Nenhum arquivo escolhido."}
        caminho = r[0] if isinstance(r, (list, tuple)) else r
        return {"ok": True, "caminho": str(caminho)}


# ── modo navegador: servidor local só da biblioteca padrão ────────────────
class _Manipulador(BaseHTTPRequestHandler):
    server_version = "Spool"
    sys_version = ""

    def log_message(self, formato, *args):                # vai para o log do Spool, não para o console
        log.debug("http: " + formato % args)

    def _hosts_ok(self) -> set[str]:
        porta = self.server.server_address[1]
        return {f"127.0.0.1:{porta}", f"localhost:{porta}"}

    def _host_valido(self) -> bool:
        """Barra DNS rebinding: só aceita o próprio endereço local."""
        return (self.headers.get("Host") or "") in self._hosts_ok()

    def _responder(self, codigo: int, corpo: bytes, tipo: str):
        self.send_response(codigo)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(corpo)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", CSP)
        self.end_headers()
        self.wfile.write(corpo)

    def _json(self, codigo: int, dados: dict):
        self._responder(codigo, json.dumps(dados, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def do_GET(self):
        if not self._host_valido():
            return self._json(403, {"ok": False, "erro": "Host não permitido."})
        caminho = self.path.split("?", 1)[0].split("#", 1)[0]
        if caminho in ("/", "/index.html"):
            try:
                corpo = (self.server.pasta_ui / "index.html").read_bytes()
            except OSError:
                return self._json(500, {"ok": False, "erro": "Interface não encontrada."})
            return self._responder(200, corpo, "text/html; charset=utf-8")
        if caminho == "/favicon.ico":
            self.send_response(204)
            self.end_headers()
            return
        self._json(404, {"ok": False, "erro": "Não encontrado."})

    def do_POST(self):
        if not self._host_valido():
            return self._json(403, {"ok": False, "erro": "Host não permitido."})
        if self.path.split("?", 1)[0] != "/api":
            return self._json(404, {"ok": False, "erro": "Não encontrado."})
        # token da sessão: barra outro usuário da máquina e páginas que adivinhem a porta
        token = self.headers.get(CAB_TOKEN) or ""
        if not hmac.compare_digest(token.encode("utf-8", "replace"), self.server.token.encode("utf-8")):
            return self._json(403, {"ok": False, "erro": "Sessão inválida: abra o Spool pelo endereço mostrado ao iniciar."})
        origem = self.headers.get("Origin")
        if origem and origem not in {"http://" + h for h in self._hosts_ok()}:
            return self._json(403, {"ok": False, "erro": "Origem não permitida."})
        # exigir JSON força o navegador a pedir licença (CORS) a qualquer outro site
        if not (self.headers.get("Content-Type") or "").lower().startswith("application/json"):
            return self._json(415, {"ok": False, "erro": "Envie application/json."})
        try:
            tam = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            tam = -1
        if tam < 0 or tam > MAX_CORPO:
            return self._json(413, {"ok": False, "erro": "Pedido grande demais."})
        bruto = self.rfile.read(tam)
        try:
            pedido = json.loads(bruto.decode("utf-8") or "{}")
        except (UnicodeDecodeError, ValueError):
            return self._json(400, {"ok": False, "erro": "Dados inválidos (JSON)."})
        if not isinstance(pedido, dict):
            return self._json(400, {"ok": False, "erro": "Dados inválidos: esperado um objeto."})
        dados = pedido.get("data")
        if isinstance(dados, str):
            texto = dados
        else:
            texto = json.dumps(dados if dados is not None else {}, ensure_ascii=False)
        self._json(200, self.server.api.hub_call(str(pedido.get("action") or ""), texto))


def criar_servidor(api: SpoolAPI, porta: int = 0, pasta_ui: Path = PASTA_UI) -> ThreadingHTTPServer:
    """Servidor HTTP em 127.0.0.1 (porta 0 = uma livre). Chame serve_forever() numa thread.

    srv.token: segredo da sessão; a página recebe em ?t= (url_servidor) e manda em X-Spool-Token.
    """
    srv = ThreadingHTTPServer(("127.0.0.1", int(porta)), _Manipulador)
    srv.daemon_threads = True
    srv.token = secrets.token_urlsafe(32)
    srv.api = api
    srv.pasta_ui = Path(pasta_ui)
    return srv


def url_servidor(srv: ThreadingHTTPServer) -> str:
    """Endereço para abrir no navegador, já com o token da sessão."""
    return f"http://127.0.0.1:{srv.server_address[1]}/?t={srv.token}"


def abrir_janela(api: SpoolAPI, debug: bool = False) -> bool:
    """Abre a janela pywebview. Sem o pacote, devolve False (o chamador cai no modo navegador)."""
    try:
        import webview
    except ImportError:
        return False
    janela = webview.create_window("Spool", url=str(PASTA_UI / "index.html"), width=1280, height=800,
                                   resizable=True, min_size=(1000, 640), background_color="#F6F7F9")
    api.janela = janela
    janela.expose(api.hub_call)
    webview.start(debug=debug)
    return True


__all__ = ["SpoolAPI", "criar_servidor", "url_servidor", "caminho_tela", "abrir_janela", "ligar_log", "PASTA_UI", "CAMPOS_PADRAO"]

if __name__ == "__main__":                                   # python -m spool é o caminho normal
    sys.exit("Use: python -m spool")
