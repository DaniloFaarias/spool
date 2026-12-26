"""Descoberta e carga dos módulos de cliente (modulos/<id>/modulo.json).

Um módulo é configuração: modulo.json, layout.json e, se precisar, regras.py.
As funções comuns (layout, histórico, volumes, etiqueta) ficam no núcleo.
"""
from __future__ import annotations

import copy
import importlib.util
import json
import logging
import re
import sys
import threading
import unicodedata
from pathlib import Path

log = logging.getLogger("spool")

RE_ID = re.compile(r"^[a-z0-9_]{1,40}$")
RE_CAMPO = re.compile(r"^[a-z0-9_]{1,40}$")
MODOS_VOLUME = ("grade", "itens", "unico")
TIPOS_BLOQUEIO = ("outro_cliente", "sem_ean", "sem_saldo")
GANCHOS = ("montar_volumes", "campos_etiqueta", "conferir")
PREFIXO_IMPORT = "_spool_mod_"
MAX_COPIAS = 20


def norm_cli(t) -> str:
    """'Atena Têxtil - Loja 3' → 'ATENA TEXTIL LOJA 3' (sem acento, maiúsculas, só letras e números)."""
    t = unicodedata.normalize("NFD", str(t or "")).encode("ascii", "ignore").decode("ascii")
    return " ".join(re.sub(r"[^A-Za-z0-9]+", " ", t).upper().split())


def validar_id(mid) -> str:
    """Id de módulo seguro para nome de pasta e arquivo; senão ValueError."""
    mid = str(mid or "")
    if not RE_ID.match(mid):
        raise ValueError(f"Id de módulo inválido: '{mid}'.")
    return mid


def _int(v, padrao: int, lo: int, hi: int, nome: str) -> int:
    if v is None:
        return padrao
    if isinstance(v, bool) or not isinstance(v, (int, float)) or int(v) != v:
        raise ValueError(f"'{nome}' deve ser número inteiro.")
    v = int(v)
    if not lo <= v <= hi:
        raise ValueError(f"'{nome}' fora do limite ({lo} a {hi}).")
    return v


def normalizar_meta(mid: str, bruto, tem_layout: bool = True) -> dict:
    """modulo.json → dict com valores padrão. Erro no essencial → ValueError."""
    if not isinstance(bruto, dict):
        raise ValueError("modulo.json deve ser um objeto.")
    if "id" in bruto and str(bruto["id"]) != mid:
        raise ValueError(f"id '{bruto['id']}' diferente da pasta '{mid}'.")

    rec = bruto.get("recursos")
    if rec is not None and not isinstance(rec, dict):
        raise ValueError("'recursos' deve ser um objeto.")
    cb = bruto.get("clientes_banco", [])
    if not isinstance(cb, list):
        raise ValueError("'clientes_banco' deve ser uma lista.")

    vol = bruto.get("volumes") or {}
    if not isinstance(vol, dict):
        raise ValueError("'volumes' deve ser um objeto.")
    modo = str(vol.get("modo") or "unico")
    if modo not in MODOS_VOLUME:
        raise ValueError(f"volumes.modo '{modo}' inválido (use {', '.join(MODOS_VOLUME)}).")
    ordem = vol.get("ordem_tamanhos", [])
    if not isinstance(ordem, list):
        raise ValueError("volumes.ordem_tamanhos deve ser uma lista.")
    volumes = {**vol, "modo": modo,
               "max_por_volume": _int(vol.get("max_por_volume"), 0, 0, 100000, "volumes.max_por_volume"),
               "ordem_tamanhos": [str(t) for t in ordem]}

    campos = []
    ids = set()
    for i, c in enumerate(bruto.get("campos") or []):
        if not isinstance(c, dict) or not RE_CAMPO.match(str(c.get("id") or "")):
            raise ValueError(f"Campo {i + 1} inválido (id em minúsculas, a-z0-9_).")
        if c["id"] in ids:
            raise ValueError(f"Campo '{c['id']}' repetido.")
        ids.add(c["id"])
        campos.append({**c, "rotulo": str(c.get("rotulo") or c["id"]), "origem": str(c.get("origem") or c["id"])})

    bloqueios = []
    for i, b in enumerate(bruto.get("bloqueios") or []):
        tipo = b.get("tipo") if isinstance(b, dict) else b
        if tipo not in TIPOS_BLOQUEIO:
            raise ValueError(f"Bloqueio {i + 1} desconhecido: '{tipo}'.")
        bloqueios.append({**(b if isinstance(b, dict) else {}), "tipo": tipo})

    consultas = bruto.get("consultas") or {}
    if not isinstance(consultas, dict) or not all(isinstance(v, str) for v in consultas.values()):
        raise ValueError("'consultas' deve ser um objeto com nomes de consulta.")

    zpl = bruto.get("zpl") or {}
    if not isinstance(zpl, dict):
        raise ValueError("'zpl' deve ser um objeto.")

    return {
        **bruto,
        "id": mid,
        "label": str(bruto.get("label") or mid.upper()),
        "sub": str(bruto.get("sub") or "Expedição"),
        "grupo": str(bruto.get("grupo") or "Clientes"),
        "icon": str(bruto.get("icon") or mid[:2].upper()),
        "icon_bg": str(bruto.get("icon_bg") or "#2c2c2e"),
        "icon_color": str(bruto.get("icon_color") or "#f2f2f7"),
        "accent": str(bruto.get("accent") or "#e63030"),
        "version": str(bruto.get("version") or ""),
        "pinned": bool(bruto.get("pinned", False)),
        "disponivel": tem_layout,
        "recursos": dict(rec or {}),
        "clientes_banco": [str(x) for x in cb if str(x).strip()],
        "copias": _int(bruto.get("copias"), 1, 1, MAX_COPIAS, "copias"),
        "volumes": volumes,
        "campos": campos,
        "bloqueios": bloqueios,
        "zpl": dict(zpl),
    }


class Modulo:
    """Um módulo carregado: id, meta (modulo.json normalizado), pasta e regras (regras.py ou None)."""

    def __init__(self, mid: str, meta: dict, pasta: Path, regras=None):
        self.id = mid
        self.meta = meta
        self.pasta = pasta
        self.regras = regras

    def gancho(self, nome: str):
        """Função de regras.py, ou None (vale o padrão do núcleo)."""
        f = getattr(self.regras, nome, None) if self.regras is not None else None
        return f if callable(f) else None

    def bloqueia(self, tipo: str) -> bool:
        return any(b["tipo"] == tipo for b in self.meta.get("bloqueios", []))

    def __repr__(self):
        return f"Modulo({self.id!r})"


class Modulos:
    """Pasta modulos/: lista, valida e carrega os módulos."""

    def __init__(self, pasta: Path):
        self.pasta = Path(pasta)
        self.erros: dict[str, str] = {}          # id → motivo de ter ficado de fora
        self._cache: dict[str, Modulo] = {}
        self._lock = threading.Lock()

    # ── leitura ──────────────────────────────────────────────────────────
    def _ler_meta(self, mid: str) -> dict:
        pasta = self.pasta / mid
        arq = pasta / "modulo.json"
        try:
            bruto = json.loads(arq.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise ValueError("modulo.json não encontrado.")
        except (OSError, ValueError) as e:
            raise ValueError(f"modulo.json ilegível: {e}")
        return normalizar_meta(mid, bruto, (pasta / "layout.json").exists())

    def ids(self) -> list[str]:
        if not self.pasta.is_dir():
            return []
        return sorted(p.name for p in self.pasta.iterdir()
                      if p.is_dir() and RE_ID.match(p.name) and (p / "modulo.json").exists())

    def listar(self) -> list[dict]:
        """Dados de todos os módulos válidos; os inválidos vão para self.erros (com aviso no log)."""
        saida, erros = [], {}
        for mid in self.ids():
            try:
                saida.append(self._ler_meta(mid))
            except ValueError as e:
                erros[mid] = str(e)
                log.warning(f"módulo '{mid}' ignorado: {e}")
        self.erros = erros
        log.info(f"módulos: {len(saida)} encontrado(s)")
        return saida

    def obter(self, mid) -> Modulo:
        """Módulo pronto para uso (com regras.py carregado). Fica em memória até recarregar()."""
        mid = validar_id(mid)
        with self._lock:
            if mid in self._cache:
                return self._cache[mid]
        pasta = self.pasta / mid
        if not (pasta / "modulo.json").exists():
            raise KeyError(f"Módulo não encontrado: '{mid}'.")
        meta = self._ler_meta(mid)
        regras = self._carregar_regras(mid, pasta / "regras.py")
        mod = Modulo(mid, meta, pasta, regras)
        with self._lock:
            self._cache[mid] = mod
        return mod

    def recarregar(self, mid=None):
        """Esquece o módulo (ou todos) para ler de novo do disco."""
        with self._lock:
            for k in ([validar_id(mid)] if mid else list(self._cache)):
                self._cache.pop(k, None)
                sys.modules.pop(PREFIXO_IMPORT + k, None)

    @staticmethod
    def _carregar_regras(mid: str, arq: Path):
        if not arq.exists():
            return None
        nome = PREFIXO_IMPORT + mid
        sys.modules.pop(nome, None)
        try:
            spec = importlib.util.spec_from_file_location(nome, str(arq))
            mod = importlib.util.module_from_spec(spec)
            sys.modules[nome] = mod
            spec.loader.exec_module(mod)
        except Exception as e:
            sys.modules.pop(nome, None)
            log.exception(f"regras.py de '{mid}' com erro")
            raise ValueError(f"regras.py de '{mid}' com erro: {e}") from e
        return mod

    # ── cliente do banco → módulo ────────────────────────────────────────
    def _prefixos(self) -> list[dict]:
        """Módulos de impressão com os começos de nome do cliente (label + clientes_banco)."""
        out = []
        for m in self.listar():
            if not m["disponivel"] or not m["recursos"].get("impressao"):
                continue
            pref = [norm_cli(m["label"])] + [norm_cli(x) for x in m["clientes_banco"]]
            out.append({"id": m["id"], "label": m["label"],
                        "prefixos": [p for p in dict.fromkeys(pref) if len(p) >= 3]})
        return out

    def modulos_do_cliente(self, cliente, mods=None) -> list[dict]:
        """Módulos cujo label (ou clientes_banco) é o começo do nome do cliente; o prefixo mais longo primeiro."""
        c = norm_cli(cliente)
        if not c:
            return []
        achados = []
        for m in (mods if mods is not None else self._prefixos()):
            # prefixo de palavra inteira: "ATENA" pega "ATENA TEXTIL", não "ATENAS MODAS"
            tam = max((len(p) for p in m["prefixos"] if c == p or c.startswith(p + " ")), default=0)
            if tam:
                achados.append((tam, m))
        achados.sort(key=lambda x: -x[0])
        return [copy.copy(m) for _, m in achados]

    def modulo_do_cliente(self, cliente) -> str:
        """Id do módulo dono do cliente, ou "" se nenhum bate."""
        cands = self.modulos_do_cliente(cliente)
        return cands[0]["id"] if cands else ""
