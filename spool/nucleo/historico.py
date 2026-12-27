"""Histórico de impressão: um arquivo por pedido, com versões e eventos.

<dados>/historico/<mid>/<parte legível>-<sha1[:8] do pedido>.json.gz (ver nome_arquivo)
{
  "formato": 1, "modulo": "atena", "pedido": "100001", "pedido_cliente": "...", "cliente": "...",
  "versoes": [
    {"id": 1, "tamanhos": [...], "total_volumes": 3, "total_pecas": 120,
     "volumes": [<volume>, ...],
     "eventos": [{"quando": "2026-12-26 10:00:00", "origem": "impressao", "posto": "CAIXA-01",
                  "volumes": [1, 2],            # só quando foi parcial
                  "motivo": "caixa avariada"}]} # só quando informado
  ]
}
Nova versão só quando os volumes mudam; senão o evento entra na última versão.
Não guarda nome de usuário, só o nome do computador (posto).
"""
from __future__ import annotations

import gzip
import hashlib
import json
import logging
import os
import re
import shutil
import threading
import time
from pathlib import Path

from .modulos import RE_ID, validar_id

log = logging.getLogger("spool")

FORMATO = 1
ORIGENS = ("impressao", "reimpressao", "pdf", "edicao")   # edicao: volumes corrigidos, sem imprimir
MAX_VERSOES = 30
MAX_LISTA = 300
MAX_ACHADOS = 40
MIN_BUSCA = 3


def agora() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def posto() -> str:
    return (os.environ.get("COMPUTERNAME") or "").strip()[:60] or "posto"


def _chave_pedido(pedido) -> str:
    p = str(pedido if pedido is not None else "").strip()
    if not p:
        raise ValueError("Pedido vazio.")
    return p


def nome_arquivo(pedido) -> str:
    """Pedido → nome de arquivo: parte legível + "-" + 8 caracteres do sha1 do pedido.

    O sha1 separa pedidos que a parte legível juntaria ("123/1" e "123_1", "ab" e "AB" no Windows).
    """
    p = _chave_pedido(pedido)
    legivel = re.sub(r"[^0-9A-Za-z-]+", "_", p).strip("_")[:60] or "pedido"
    return f"{legivel}-{hashlib.sha1(p.encode('utf-8')).hexdigest()[:8]}.json.gz"


def nome_antigo(pedido) -> str | None:
    """Nome usado antes do sha1 (só para ler arquivos antigos)."""
    p = re.sub(r"[^\w.\-]+", "_", str(pedido or "").strip()).strip(".")
    return f"{p[:80]}.json.gz" if p else None


def _legivel_do_nome(nome: str) -> str:
    """Parte legível do nome do arquivo (sem o sha1 e sem a extensão)."""
    base = nome[:-len(".json.gz")] if nome.endswith(".json.gz") else nome
    m = re.fullmatch(r"(.+)-[0-9a-f]{8}", base)
    return m.group(1) if m else base


def _so_alfanum(texto: str) -> str:
    return re.sub(r"[^0-9A-Z]", "", str(texto).upper())


# ── gravação segura (também usada por spool.modelos) ─────────────────────
_TRAVAS: dict[str, threading.RLock] = {}
_TRAVAS_LOCK = threading.Lock()


def trava_arquivo(arq) -> threading.RLock:
    """Trava (reentrante) do arquivo, a mesma para todas as instâncias do processo."""
    chave = os.path.normcase(os.path.abspath(str(arq)))
    with _TRAVAS_LOCK:
        t = _TRAVAS.get(chave)
        if t is None:
            t = _TRAVAS[chave] = threading.RLock()
        return t


def tmp_unico(arq: Path) -> Path:
    """Temporário ao lado do arquivo, com nome único por processo e thread."""
    return arq.with_name(f"{arq.name}.{os.getpid()}.{threading.get_ident()}.tmp")


def substituir(origem: Path, destino: Path, tentativas: int = 20, pausa: float = 0.05):
    """os.replace; no Windows, arquivo aberto por um leitor dá PermissionError: tenta de novo."""
    for i in range(tentativas):
        try:
            os.replace(origem, destino)
            return
        except PermissionError:
            if i == tentativas - 1:
                raise
            time.sleep(pausa)


def gravar_bytes(arq: Path, dados: bytes):
    """Grava em temporário único, fsync e substitui (atômico)."""
    tmp = tmp_unico(arq)
    try:
        with open(tmp, "wb") as f:
            f.write(dados)
            f.flush()
            os.fsync(f.fileno())
        substituir(tmp, arq)
    finally:
        if tmp.exists():
            tmp.unlink()


def _sem_json_estranho(dados):
    """Cópia só com tipos JSON (data, Decimal etc. viram texto)."""
    return json.loads(json.dumps(dados, ensure_ascii=False, default=str))


def _pecas(volumes) -> int:
    t = 0
    for v in volumes or []:
        try:
            t += int(v.get("total", 0) or 0)
        except (TypeError, ValueError):
            pass
    return t


class Historico:
    def __init__(self, pasta_dados: Path):
        self.pasta = Path(pasta_dados) / "historico"

    # ── arquivos ─────────────────────────────────────────────────────────
    def _arq(self, mid, pedido) -> Path:
        return self.pasta / validar_id(mid) / nome_arquivo(pedido)

    @staticmethod
    def _ler(arq: Path) -> dict:
        with gzip.open(arq, "rt", encoding="utf-8") as f:
            return json.load(f)

    @staticmethod
    def _valido(doc) -> bool:
        return isinstance(doc, dict) and isinstance(doc.get("versoes"), list)

    def _ler_ou_bak(self, arq: Path) -> dict:
        """Lê o arquivo; ilegível → o .bak; os dois ruins → ValueError."""
        for a in (arq, arq.with_name(arq.name + ".bak")):
            try:
                doc = self._ler(a)
            except (ValueError, OSError, EOFError):
                continue
            if self._valido(doc):
                return doc
        raise ValueError(f"Histórico {arq.name} ilegível.")

    def _migrar_antigo(self, arq: Path, ped: str):
        """Arquivo no nome antigo (sem sha1) do mesmo pedido passa para o nome novo."""
        antigo = nome_antigo(ped)
        if not antigo or antigo == arq.name:
            return
        velho = arq.with_name(antigo)
        if not velho.exists():
            return
        try:
            doc = self._ler(velho)
        except (ValueError, OSError, EOFError):
            return
        if not self._valido(doc) or str(doc.get("pedido", "")).strip() != ped:
            return                                     # outro pedido caiu no mesmo nome antigo
        substituir(velho, arq)
        vbak = velho.with_name(velho.name + ".bak")
        if vbak.exists():
            substituir(vbak, arq.with_name(arq.name + ".bak"))
        log.info(f"histórico: {velho.name} renomeado para {arq.name}")

    def _abrir(self, mid, pedido) -> tuple[Path, dict | None, bool]:
        """(arquivo, doc, principal_legivel). Chamar com a trava do arquivo.

        Principal ilegível: guarda como .corrompido e usa o .bak. doc None = não existe (ou nada legível).
        Arquivo de outro pedido → LookupError.
        """
        ped = _chave_pedido(pedido)
        arq = self._arq(mid, ped)
        if not arq.exists():
            self._migrar_antigo(arq, ped)
        if arq.exists():
            try:
                doc = self._ler(arq)
            except (ValueError, OSError, EOFError) as e:
                doc = e
            if self._valido(doc):
                if str(doc.get("pedido", "")).strip() != ped:
                    raise LookupError(f"O arquivo {arq.name} é de outro pedido ({doc.get('pedido')}).")
                return arq, doc, True
            log.warning(f"histórico {arq.name} ilegível ({doc if isinstance(doc, Exception) else 'formato'}); "
                        "guardado como .corrompido, tentando o .bak")
            shutil.copy2(arq, arq.with_name(arq.name + ".corrompido"))
        bak = arq.with_name(arq.name + ".bak")
        if bak.exists():
            try:
                doc = self._ler(bak)
                if self._valido(doc) and str(doc.get("pedido", "")).strip() == ped:
                    return arq, doc, False
            except (ValueError, OSError, EOFError):
                pass
            log.warning(f"histórico {bak.name} também ilegível")
        return arq, None, False

    @staticmethod
    def _gravar(arq: Path, doc: dict, principal_legivel: bool = True):
        """Temporário único + fsync + os.replace; o anterior vai para .bak só se estiver legível."""
        arq.parent.mkdir(parents=True, exist_ok=True)
        dados = gzip.compress(json.dumps(doc, ensure_ascii=False).encode("utf-8"))
        if principal_legivel and arq.exists():
            gravar_bytes(arq.with_name(arq.name + ".bak"), arq.read_bytes())
        gravar_bytes(arq, dados)

    # ── gravação ─────────────────────────────────────────────────────────
    def registrar(self, mid, origem: str, pedido: dict, volumes=None, versao=None, motivo="") -> dict:
        """Registra uma impressão do pedido processado.

        volumes: números dos volumes impressos (None = todos).
        versao: grava o evento nesta versão (reimpressão de versão antiga), sem comparar volumes.
        Devolve {"versao": id, "nova": bool}.
        """
        if origem not in ORIGENS:
            raise ValueError(f"Origem inválida: '{origem}'.")
        if not isinstance(pedido, dict) or not str(pedido.get("pedido") or "").strip():
            raise ValueError("Pedido inválido para o histórico.")
        ped = _chave_pedido(pedido["pedido"])
        with trava_arquivo(self._arq(mid, ped)):
            try:
                arq, doc, legivel = self._abrir(mid, ped)
            except LookupError as e:                   # nunca grava por cima de outro pedido
                raise ValueError(str(e)) from e
            if doc is None:
                doc = {"formato": FORMATO, "modulo": mid, "pedido": ped, "versoes": []}
            doc["pedido_cliente"] = str(pedido.get("pedido_cliente") or doc.get("pedido_cliente") or "")
            doc["cliente"] = str(pedido.get("cliente") or doc.get("cliente") or "")

            novos = _sem_json_estranho(pedido.get("volumes") or [])
            evento = {"quando": agora(), "origem": origem, "posto": posto()}
            if motivo:
                evento["motivo"] = str(motivo)[:400]
            if volumes is not None:
                nums = sorted({int(n) for n in volumes})
                todos = sorted(int(v.get("vol", 0)) for v in novos)
                if nums != todos:
                    evento["volumes"] = nums

            vs = doc["versoes"]
            alvo, nova = None, False
            if versao is not None:
                alvo = next((v for v in vs if v.get("id") == int(versao)), None)
                if alvo is None:
                    raise LookupError(f"Versão {versao} não encontrada.")
            elif vs and vs[-1].get("volumes") == novos:
                alvo = vs[-1]
            if alvo is None:
                nid = max((v.get("id", 0) for v in vs), default=0) + 1
                alvo = {"id": nid, "tamanhos": list(pedido.get("tamanhos") or []),
                        "total_volumes": len(novos), "total_pecas": _pecas(novos),
                        "volumes": novos, "eventos": []}
                vs.append(alvo)
                doc["versoes"] = vs[-MAX_VERSOES:]
                nova = True
            alvo.setdefault("eventos", []).append(evento)
            self._gravar(arq, doc, legivel)
        log.info(f"histórico: {mid}/{doc['pedido']} {origem} (versão {alvo['id']}{', nova' if nova else ''})")
        return {"versao": alvo["id"], "nova": nova}

    # ── leitura ──────────────────────────────────────────────────────────
    def carregar(self, mid, pedido) -> dict:
        """Documento do pedido; principal ilegível → o .bak. Não achou → LookupError."""
        arq = self._arq(mid, pedido)
        with trava_arquivo(arq):
            arq, doc, _ = self._abrir(mid, pedido)
            if doc is None:
                if arq.exists():
                    raise ValueError(f"Histórico do pedido {pedido} ilegível (e sem cópia .bak legível).")
                raise LookupError("Pedido não encontrado no histórico.")
            return doc

    @staticmethod
    def versao(doc: dict, versao=None) -> dict:
        """Versão pedida; senão a última."""
        vs = doc.get("versoes") or []
        if not vs:
            raise LookupError("Pedido sem versões no histórico.")
        if versao is None:
            return vs[-1]
        v = next((x for x in vs if x.get("id") == int(versao)), None)
        if v is None:
            raise LookupError(f"Versão {versao} não encontrada.")
        return v

    @staticmethod
    def _resumo(doc: dict) -> dict:
        vs = doc.get("versoes") or []
        ult = vs[-1] if vs else {}
        eventos = [e for v in vs for e in v.get("eventos") or []]
        impressos = [e.get("quando", "") for e in eventos if e.get("origem") == "impressao"]
        return {"modulo": doc.get("modulo", ""), "pedido": str(doc.get("pedido", "")),
                "pedido_cliente": str(doc.get("pedido_cliente", "")), "cliente": str(doc.get("cliente", "")),
                "versoes": len(vs), "volumes": ult.get("total_volumes", 0), "pecas": ult.get("total_pecas", 0),
                "impresso_em": max(impressos, default=""),
                "quando": max((e.get("quando", "") for e in eventos), default="")}

    def listar(self, mid) -> list[dict]:
        """Pedidos do módulo, o mais recente primeiro."""
        pasta = self.pasta / validar_id(mid)
        if not pasta.is_dir():
            return []
        arqs = sorted(pasta.glob("*.json.gz"), key=lambda a: a.stat().st_mtime, reverse=True)
        saida = []
        for arq in arqs[:MAX_LISTA]:
            try:
                saida.append(self._resumo(self._ler_ou_bak(arq)))
            except (ValueError, OSError, EOFError, AttributeError):
                continue                               # em gravação ou ilegível
        saida.sort(key=lambda r: r["quando"], reverse=True)
        return saida

    def buscar(self, termo) -> list[dict]:
        """Pedido (parte do número) no histórico de todos os módulos. Mínimo de 3 caracteres.

        Compara só letras e números ("2026/77" acha "AT-2026/77"), pela parte legível do nome do arquivo.
        """
        t = re.sub(r"[^0-9A-Za-z_-]", "", str(termo or ""))[:30].upper()
        tn = _so_alfanum(t)
        if len(t) < MIN_BUSCA or len(tn) < MIN_BUSCA:
            raise ValueError(f"Digite pelo menos {MIN_BUSCA} caracteres do pedido.")
        achados = []
        if not self.pasta.is_dir():
            return achados
        for pasta in sorted(p for p in self.pasta.iterdir() if p.is_dir() and RE_ID.match(p.name)):
            for arq in pasta.glob("*.json.gz"):
                if tn not in _so_alfanum(_legivel_do_nome(arq.name)):
                    continue
                try:
                    r = self._resumo(self._ler_ou_bak(arq))
                except (ValueError, OSError, EOFError, AttributeError):
                    continue
                r["modulo"] = pasta.name
                achados.append(r)
        achados.sort(key=lambda a: a["quando"], reverse=True)
        log.info(f"histórico: busca '{t}' → {len(achados)} pedido(s)")
        return achados[:MAX_ACHADOS]

    # ── remoção ──────────────────────────────────────────────────────────
    def apagar_versao(self, mid, pedido, versao) -> dict:
        """Apaga uma versão; se era a última que sobrava, apaga o pedido."""
        with trava_arquivo(self._arq(mid, pedido)):
            arq, doc, legivel = self._abrir(mid, pedido)
            if doc is None:
                raise LookupError("Pedido não encontrado no histórico.")
            antes = len(doc.get("versoes") or [])
            doc["versoes"] = [v for v in doc.get("versoes") or [] if v.get("id") != int(versao)]
            if len(doc["versoes"]) == antes:
                raise LookupError(f"Versão {versao} não encontrada.")
            if not doc["versoes"]:
                self.apagar_pedido(mid, pedido)
                return {"ok": True, "pedido_apagado": True, "msg": f"Pedido {pedido} apagado do histórico."}
            self._gravar(arq, doc, legivel)
        return {"ok": True, "pedido_apagado": False, "msg": f"Versão {int(versao)} apagada."}

    def apagar_pedido(self, mid, pedido) -> dict:
        arq = self._arq(mid, pedido)
        with trava_arquivo(arq):
            if not arq.exists():
                self._migrar_antigo(arq, _chave_pedido(pedido))
            bak = arq.with_name(arq.name + ".bak")
            if not arq.exists() and not bak.exists():
                raise LookupError("Pedido não encontrado no histórico.")
            for x in (arq, bak):
                if x.exists():
                    x.unlink()
        log.info(f"histórico: {mid}/{pedido} apagado")
        return {"ok": True, "msg": f"Pedido {pedido} apagado do histórico."}
