"""Expedição: buscar pedidos → montar volumes → conferir → imprimir → registrar.

No Spool, as funções que antes cada módulo repetia ficam aqui, uma vez só. O módulo só configura
(modulo.json) e, se precisar, sobrepõe um gancho em regras.py.
"""
from __future__ import annotations

import copy
import logging
import re
import threading
from fractions import Fraction

from spool.banco.nenhum import SemBanco

from . import ajustes
from .modulos import norm_cli, validar_id

log = logging.getLogger("spool")

CONSULTA_DONO = "hub/cliente_pedido"
CONSULTA_ITENS = "comum/pedido_itens"
MODULO_HUB = "@hub"
MAX_PEDIDOS = 200
MAX_LINHAS = 5000                 # linhas de planilha por pedido
# ordem das letras; números vêm antes, em ordem numérica; o resto, alfabético no fim
MAX_TAMANHOS = 10                 # colunas de tamanho que a tabela do motor ZPL aceita
ORDEM_TAMANHOS = ["RN", "PP", "P", "M", "G", "GG", "XG", "XGG", "EG", "EGG", "G1", "G2", "G3", "G4", "U", "UN", "UNICO"]


# ── utilidades ───────────────────────────────────────────────────────────
def linhas_dict(res) -> list[dict]:
    """{"colunas", "linhas"} → lista de dicts (o mesmo que spool.banco.linhas_dict)."""
    cols = list(res.get("colunas") or [])
    return [dict(zip(cols, l)) for l in res.get("linhas") or []]


def _v(linha: dict, chave: str, padrao=None):
    """Coluna sem diferença de caixa."""
    if chave in linha:
        return linha[chave]
    up = chave.upper()
    for k, v in linha.items():
        if str(k).upper() == up:
            return v
    return padrao


def _s(v) -> str:
    return "" if v is None else str(v).strip()


def _qtd(v) -> int:
    try:
        return max(0, int(float(str(v).replace(",", "."))))
    except (TypeError, ValueError):
        return 0


def _valor_comum(linhas: list, coluna: str) -> str:
    """Valor da coluna no volume. Itens com valores diferentes → "DIVERSOS", nunca o de um deles:
    lote ou validade de outro produto na etiqueta é pior do que nenhum. EAN misto fica vazio."""
    valores = list(dict.fromkeys(_s(l.get(coluna)) for l in linhas))
    if len(valores) == 1:
        return valores[0]
    return "" if coluna.upper() == "EAN" else "DIVERSOS"


def _escalar(v) -> bool:
    return v is None or isinstance(v, (str, int, float, bool))


def chave_tamanho(ordem: list):
    pos = {t.upper(): i for i, t in enumerate(ordem or [])}
    base = {t: i for i, t in enumerate(ORDEM_TAMANHOS)}

    def chave(t):
        u = str(t).upper()
        if u in pos:
            return (0, pos[u], "")
        try:
            return (1, float(u.replace(",", ".")), "")
        except ValueError:
            pass
        return (2, base[u], "") if u in base else (3, 0, u)
    return chave


def _limpar_pedidos(pedidos) -> list[str]:
    if isinstance(pedidos, str):
        pedidos = re.split(r"[\s,;]+", pedidos)
    saida = []
    for p in pedidos or []:
        p = re.sub(r"[^0-9A-Za-z_.\-/]", "", str(p))[:40]
        if p and p not in saida:
            saida.append(p)
    return saida


# ── montagem padrão dos volumes ──────────────────────────────────────────
def _quantidade_item(linha: dict) -> int:
    q = _v(linha, "QTDE_ENTREGAR")
    return _qtd(q if q is not None else _v(linha, "QUANTIDADE"))


def _cabem(q: int, usado: Fraction, limite: int) -> int:
    """Quantas de q ainda entram na caixa. usado: fração já ocupada; limite: quantas enchem uma caixa (0 = sem limite)."""
    return min(q, int((1 - usado) * limite)) if limite else q


def _ocupa(q: int, limite: int) -> Fraction:
    return Fraction(q, limite) if limite else Fraction(0)


def montar_grade(itens: list, maximo: int, max_cores: int, ordem_tam: list, limite=None) -> list[dict]:
    """Moda: agrupa por referência + cor com os tamanhos e enche volumes de até `maximo` peças.

    Um volume leva uma referência só (a etiqueta mostra a referência), até `max_cores` linhas de cor.
    Enche na ordem cor → tamanho; uma cor ou um tamanho pode continuar no volume seguinte.
    limite(referência, tamanho) → quantas peças enchem uma caixa (cadastro do cliente); sem ele, `maximo`.
    Tamanhos com limites diferentes na mesma caixa somam a fração que cada um ocupa.
    Cada volume leva em extra.tamanhos só os tamanhos da sua referência (colunas da etiqueta).
    """
    chave = chave_tamanho(ordem_tam)
    limite = limite or (lambda ref, tam: maximo)
    refs: dict[str, dict] = {}
    for l in itens:
        q = _quantidade_item(l)
        if q <= 0:
            continue
        ref = _s(_v(l, "REFERENCIA"))
        r = refs.setdefault(ref, {"descricao": _s(_v(l, "DESCRICAO")), "cores": {}})
        tams = r["cores"].setdefault(_s(_v(l, "COR")), {})
        t = _s(_v(l, "TAMANHO")) or "U"
        tams[t] = tams.get(t, 0) + q

    volumes = []
    for ref, r in refs.items():
        atual, usado = None, Fraction(0)
        tams_ref = sorted({t for tams in r["cores"].values() for t in tams}, key=chave)

        def novo():
            v = {"grade": [], "total": 0,
                 "extra": {"referencia": ref, "descricao": r["descricao"], "tamanhos": list(tams_ref)}}
            volumes.append(v)
            return v

        for cor, tams in r["cores"].items():
            for t in sorted(tams, key=chave):
                q, lim = tams[t], limite(ref, t)
                while q > 0:
                    linha = atual["grade"][-1] if atual and atual["grade"] and atual["grade"][-1]["cor"] == cor else None
                    cheio = atual is None or not _cabem(q, usado, lim)
                    sem_linha = linha is None and atual is not None and len(atual["grade"]) >= max_cores
                    if cheio or sem_linha:
                        atual, linha, usado = novo(), None, Fraction(0)
                    if linha is None:
                        linha = {"cor": cor, "fim": "", "tams": {}, "tt": 0}
                        atual["grade"].append(linha)
                    take = _cabem(q, usado, lim)
                    usado += _ocupa(take, lim)
                    linha["tams"][t] = linha["tams"].get(t, 0) + take
                    linha["tt"] += take
                    atual["total"] += take
                    q -= take
    return volumes


def montar_itens(itens: list, maximo: int, limite=None) -> list[dict]:
    """Outros setores: uma linha por item, sem tamanhos; até `maximo` unidades por volume (limite: ver montar_grade)."""
    volumes, atual, usado = [], None, Fraction(0)
    for l in itens:
        q = _quantidade_item(l)
        base = {"cor": _s(_v(l, "COR")), "fim": "", "referencia": _s(_v(l, "REFERENCIA")),
                "descricao": _s(_v(l, "DESCRICAO")), "ean": _s(_v(l, "EAN")),
                "unidade": _s(_v(l, "UNIDADE")), "tams": {}}
        lim = maximo
        if limite:
            lim = limite(base["referencia"], _s(_v(l, "TAMANHO")))
            if _s(_v(l, "TAMANHO")):
                base["tamanho"] = _s(_v(l, "TAMANHO"))      # a conferência da caixa precisa dele depois
        while q > 0:
            if atual is None or not _cabem(q, usado, lim):
                atual, usado = {"grade": [], "total": 0, "extra": {}}, Fraction(0)
                volumes.append(atual)
            take = _cabem(q, usado, lim)
            usado += _ocupa(take, lim)
            atual["grade"].append({**base, "tt": take})
            atual["total"] += take
            q -= take
    for v in volumes:
        refs = list(dict.fromkeys(g["referencia"] for g in v["grade"]))
        v["extra"].update(referencia=refs[0] if len(refs) == 1 else "DIVERSOS",
                          descricao=v["grade"][0]["descricao"] if len(refs) == 1 else f"{len(refs)} itens")
    return volumes


def montar_unico(itens: list, ordem_tam: list) -> list[dict]:
    """Um volume com tudo: grade (com "fim" = referência) se houver tamanhos, senão itens."""
    if any(_s(_v(l, "TAMANHO")) for l in itens):
        vols = montar_grade(itens, 0, 10 ** 6, ordem_tam)
        if not vols:
            return []
        grade = [{**g, "fim": v["extra"]["referencia"]} for v in vols for g in v["grade"]]
        refs = list(dict.fromkeys(v["extra"]["referencia"] for v in vols))
        return [{"grade": grade, "total": sum(v["total"] for v in vols),
                 "extra": {"referencia": refs[0] if len(refs) == 1 else "DIVERSOS",
                           "descricao": vols[0]["extra"]["descricao"] if len(refs) == 1 else f"{len(refs)} referências"}}]
    vols = montar_itens(itens, 0)
    return vols[:1]


def ocupacao(volume: dict, limite) -> Fraction:
    """Fração da caixa que o volume usa (acima de 1 = passou)."""
    ref = (volume.get("extra") or {}).get("referencia")
    soma = Fraction(0)
    for g in volume.get("grade") or []:
        r = g.get("referencia") or g.get("fim") or ref
        partes = g.get("tams") or {g.get("tamanho") or "": g.get("tt")}
        soma += sum((_ocupa(_qtd(q), limite(r, t)) for t, q in partes.items()), Fraction(0))
    return soma


def _do_cliente(volume: dict, campo: str) -> str:
    """Referência ou cor como o cliente lê, para o volume todo; linhas diferentes → "DIVERSOS"."""
    ref = (volume.get("extra") or {}).get("referencia") if campo == "referencia" else ""
    grade = volume.get("grade") or []
    valores = {_s(g.get(campo + "_cliente") or g.get(campo) or (campo == "referencia" and g.get("fim")) or ref) for g in grade}
    valores -= {""}
    return valores.pop() if len(valores) == 1 else "DIVERSOS" if valores else _s(ref)


def numerar(volumes: list, pedido: str) -> list[dict]:
    """Completa vol, total_vol, pedido e total em cada volume."""
    n = len(volumes)
    for i, v in enumerate(volumes, 1):
        v["vol"], v["total_vol"], v["pedido"] = i, n, pedido
        v.setdefault("grade", [])
        v.setdefault("extra", {})
        if "total" not in v:
            v["total"] = sum(_qtd(g.get("tt", 0)) for g in v["grade"])
    return volumes


# ── expedição ────────────────────────────────────────────────────────────
class Expedicao:
    def __init__(self, banco, modulos, layouts, historico, impressora, motor=None, cadastros=None):
        self.banco = banco
        self.modulos = modulos
        self.layouts = layouts
        self.historico = historico
        self.impressora = impressora
        self.cadastros = cadastros                     # quantidade por caixa e de-para (nucleo.cadastros)
        self._motor = motor
        self._processados: dict[str, dict] = {}
        self._bases: dict[str, dict] = {}              # dados de origem do processado, para ajustar sem consultar de novo
        self._planilha: dict | None = None             # planilha aberta: {"arquivo", "linhas", "pedidos": {número: ...}}
        self._lock = threading.Lock()

    # ── apoio ────────────────────────────────────────────────────────────
    def _zpl(self):
        if self._motor is None:
            from spool.zpl import motor    # importado aqui: o núcleo não depende do motor para carregar
            self._motor = motor
        return self._motor.zpl_etiqueta

    def _donos(self, pedidos: list[str]) -> dict[str, dict]:
        """Cabeçalho de cada pedido. A planilha aberta vale antes do banco."""
        achados = {}
        for p in pedidos:
            x = self._da_planilha(p)
            if x:
                achados[p] = {"PEDIDO": p, "PEDIDO_CLIENTE": x["pedido_cliente"], "CLIENTE": x["cliente"],
                              "ORIGEM": "planilha"}
        resto = [p for p in pedidos if p not in achados]
        if resto:
            try:
                res = self.banco.consultar(MODULO_HUB, CONSULTA_DONO, (resto,))
            except SemBanco:                           # só planilha: o que não está nela não existe
                return achados
            achados.update({_s(_v(l, "PEDIDO")): l for l in linhas_dict(res)})
        return achados

    # ── planilha aberta ──────────────────────────────────────────────────
    def abrir_planilha(self, pedidos, arquivo="") -> dict:
        """Pedidos de planilha.ler_pedidos() → mesma resposta de identificar(), pelo nome do cliente.

        Fica aberta até fechar_planilha() ou outra planilha: buscar, identificar e processar passam a
        achar estes pedidos antes de ir ao banco.
        """
        guardados = {}
        for g in pedidos or []:
            numero = _s(g.get("pedido"))
            limpo = _limpar_pedidos(numero)
            if limpo != [numero]:
                raise ValueError(f"Número de pedido inválido na planilha: '{numero[:40]}'.")
            linhas = g["linhas"]
            if len(linhas) > MAX_LINHAS:
                raise ValueError(f"No máximo {MAX_LINHAS} linhas por pedido.")

            def valores(col):
                return list(dict.fromkeys(_s(_v(l, col)) for l in linhas if _s(_v(l, col))))

            clientes, ocs = valores("CLIENTE"), valores("PEDIDO_CLIENTE")
            bloqueios, avisos = [], [f"Planilha: {a}" for a in g.get("avisos") or []]
            if len({norm_cli(c) for c in clientes}) > 1:
                bloqueios.append(f"Pedido {numero} tem mais de um cliente na planilha: {', '.join(clientes[:3])}.")
            if len(ocs) > 1:
                avisos.append(f"Mais de um pedido do cliente nas linhas ({', '.join(ocs[:3])}); a etiqueta leva {ocs[0]}.")
            guardados[numero] = {"linhas": copy.deepcopy(linhas), "cliente": (clientes or [""])[0],
                                 "pedido_cliente": (ocs or [""])[0], "bloqueios": bloqueios, "avisos": avisos}
        if not guardados:
            raise ValueError("A planilha não tem pedidos.")
        with self._lock:
            self._planilha = {"arquivo": _s(arquivo), "linhas": sum(len(x["linhas"]) for x in guardados.values()),
                              "pedidos": guardados}
        lista = list(guardados)
        return {**self._por_cliente(lista, self._donos(lista)), "planilha": self.planilha_aberta()}

    def fechar_planilha(self):
        with self._lock:
            self._planilha = None

    def planilha_aberta(self) -> dict | None:
        with self._lock:
            p = self._planilha
            return {"arquivo": p["arquivo"], "linhas": p["linhas"], "pedidos": len(p["pedidos"])} if p else None

    def _da_planilha(self, pedido: str) -> dict | None:
        with self._lock:
            x = (self._planilha or {"pedidos": {}})["pedidos"].get(pedido)
            return copy.deepcopy(x) if x else None

    def _dono(self, linha: dict) -> str:
        """Módulo dono do pedido: coluna MODULO; sem ela, pelo nome do cliente (prefixos)."""
        m = _s(_v(linha, "MODULO")).lower()
        if m:
            return m
        return self.modulos.modulo_do_cliente(_v(linha, "CLIENTE"))

    def _label(self, mid: str) -> str:
        try:
            return self.modulos.obter(mid).meta["label"]
        except (KeyError, ValueError):
            return mid

    def processado(self, mid) -> dict | None:
        with self._lock:
            p = self._processados.get(validar_id(mid))
        return copy.deepcopy(p) if p else None

    # ── identificar ──────────────────────────────────────────────────────
    def identificar(self, pedidos) -> dict:
        """Números de pedido → clientes, sem ninguém escolher o módulo antes.

        grupos: um por módulo, na ordem em que os pedidos foram digitados, cada um com a sua fila.
        sem_modulo: o pedido existe, mas nenhum módulo atende o cliente; "dono" vem preenchido
        quando o banco aponta um módulo que não está instalado (ou não imprime).
        """
        vazio = {"grupos": [], "sem_modulo": [], "nao_encontrados": []}
        lista = _limpar_pedidos(pedidos)
        if not lista:
            return {"ok": False, "erro": "Informe ao menos um pedido.", **vazio}
        if len(lista) > MAX_PEDIDOS:
            return {"ok": False, "erro": f"No máximo {MAX_PEDIDOS} pedidos por vez.", **vazio}
        try:
            donos = self._donos(lista)
        except Exception as e:
            log.exception("identificar: consulta de pedidos falhou")
            return {"ok": False, "erro": f"Erro ao consultar pedidos: {e}", **vazio}
        return self._por_cliente(lista, donos)

    def _por_cliente(self, lista: list[str], donos: dict[str, dict]) -> dict:
        """Separa os pedidos em uma fila por módulo (resposta de identificar)."""
        grupos, sem, nao = {}, [], []
        for p in lista:
            l = donos.get(p)
            if l is None:
                nao.append(p)
                continue
            dono = self._dono(l)
            item = self._item_fila(p, l, dono)
            if dono and self._imprime(dono):
                g = grupos.setdefault(dono, {"modulo": dono, "label": self._label(dono), "fila": []})
                g["fila"].append(item)
            else:
                sem.append({**item, "dono": dono})
        log.info(f"identificar: {len(lista)} pedido(s), {len(grupos)} cliente(s), {len(sem)} sem módulo, "
                 f"{len(nao)} não encontrado(s)")
        return {"ok": True, "grupos": list(grupos.values()), "sem_modulo": sem, "nao_encontrados": nao}

    @staticmethod
    def _item_fila(pedido: str, linha: dict, dono: str) -> dict:
        return {"pedido": pedido, "pedido_cliente": _s(_v(linha, "PEDIDO_CLIENTE")),
                "cliente": _s(_v(linha, "CLIENTE")), "status": _s(_v(linha, "STATUS")), "modulo": dono,
                "origem": _s(_v(linha, "ORIGEM")) or "banco"}

    def _imprime(self, mid: str) -> bool:
        try:
            meta = self.modulos.obter(mid).meta
            return bool(meta["disponivel"] and meta["recursos"].get("impressao"))
        except (KeyError, ValueError):
            return False

    # ── buscar ───────────────────────────────────────────────────────────
    def buscar(self, mid, pedidos) -> dict:
        """Pedidos → fila do módulo; pedido de outro cliente vai para "fora"."""
        mid = validar_id(mid)
        lista = _limpar_pedidos(pedidos)
        if not lista:
            return {"ok": False, "erro": "Informe ao menos um pedido.", "fila": [], "fora": []}
        if len(lista) > MAX_PEDIDOS:
            return {"ok": False, "erro": f"No máximo {MAX_PEDIDOS} pedidos por vez.", "fila": [], "fora": []}
        try:
            donos = self._donos(lista)
        except Exception as e:
            log.exception("buscar: consulta de pedidos falhou")
            return {"ok": False, "erro": f"Erro ao consultar pedidos: {e}", "fila": [], "fora": []}
        fila, fora, nao = [], [], []
        for p in lista:
            l = donos.get(p)
            if l is None:
                nao.append(p)
                continue
            dono = self._dono(l)
            item = self._item_fila(p, l, dono)
            if dono and dono != mid:
                fora.append({**item, "label": self._label(dono)})
            else:
                if not dono:
                    log.info(f"buscar: cliente sem módulo '{item['cliente']}' (use clientes_banco no modulo.json)")
                fila.append(item)
        r = {"ok": True, "fila": fila, "fora": fora, "nao_encontrados": nao}
        log.info(f"buscar {mid}: {len(fila)} na fila, {len(fora)} de outro cliente, {len(nao)} não encontrado(s)")
        return r

    # ── processar ────────────────────────────────────────────────────────
    def processar(self, mid, pedido) -> dict:
        """Itens do pedido → volumes, campos e bloqueios. Fica guardado para imprimir()."""
        mod = self.modulos.obter(mid)
        ped = (_limpar_pedidos([pedido]) or [""])[0]
        if not ped:
            raise ValueError("Pedido inválido.")
        x = self._da_planilha(ped)
        if x:
            return self.processar_linhas(mod.id, x["linhas"], ped, x["pedido_cliente"], x["cliente"],
                                         x["avisos"], x["bloqueios"])
        consultar = self.banco.para_modulo(mod.id)
        itens = linhas_dict(consultar((mod.meta.get("consultas") or {}).get("itens") or CONSULTA_ITENS, [ped]))
        itens = [l for l in itens if _s(_v(l, "PEDIDO")) in ("", ped)]
        primeiro = itens[0] if itens else {}

        bloqueios, avisos = [], []
        if mod.bloqueia("outro_cliente"):
            try:
                l = self._donos([ped]).get(ped)
            except Exception as e:
                log.exception("processar: consulta do dono falhou")
                l = None
                bloqueios.append(f"Não consegui conferir o cliente do pedido ({e}).")
            if l is not None:
                dono = self._dono(l)
                if dono and dono != mod.id:
                    bloqueios.append(f"Pedido {ped} é de outro cliente ({self._label(dono)}).")
                primeiro = primeiro or l
        if not itens:
            bloqueios.append(f"Pedido {ped} não encontrado ou sem itens.")
        return self._montar(mod, ped, itens, _s(_v(primeiro, "PEDIDO_CLIENTE")), _s(_v(primeiro, "CLIENTE")),
                            bloqueios, avisos)

    def processar_linhas(self, mid, linhas, pedido=None, pedido_cliente=None, cliente=None,
                         avisos=None, bloqueios=None) -> dict:
        """Linhas de planilha (colunas de comum/pedido_itens) → o mesmo que processar(), sem banco.

        pedido, pedido_cliente e cliente vêm da primeira linha quando não informados.
        avisos: da leitura da planilha; entram antes dos avisos do pedido.
        Mais de um PEDIDO na planilha → ValueError. Fica guardado para imprimir().
        """
        mod = self.modulos.obter(mid)
        itens = []
        for l in linhas or []:
            if not isinstance(l, dict):
                raise ValueError("Cada linha deve ser um dicionário.")
            itens.append({str(k).strip().upper(): v for k, v in l.items()})
        if len(itens) > MAX_LINHAS:
            raise ValueError(f"No máximo {MAX_LINHAS} linhas por pedido.")
        nos_itens = list(dict.fromkeys(_s(l.get("PEDIDO")) for l in itens if _s(l.get("PEDIDO"))))
        if len(nos_itens) > 1:
            raise ValueError(f"A planilha tem {len(nos_itens)} pedidos ({', '.join(nos_itens[:5])}"
                             f"{' …' if len(nos_itens) > 5 else ''}). Use uma planilha por pedido.")
        bruto = pedido if _s(pedido) else (nos_itens[0] if nos_itens else "")
        ped = (_limpar_pedidos([_s(bruto)]) or [""])[0]
        if not ped:
            raise ValueError("Informe o número do pedido (coluna PEDIDO ou campo pedido).")

        def primeiro_valor(col):
            return next((_s(l.get(col)) for l in itens if _s(l.get(col))), "")

        pc = _s(pedido_cliente) or primeiro_valor("PEDIDO_CLIENTE")
        cli = _s(cliente) or primeiro_valor("CLIENTE")
        for l in itens:                                # cada linha com o mesmo cabeçalho do pedido
            l["PEDIDO"], l["PEDIDO_CLIENTE"], l["CLIENTE"] = ped, pc, cli

        bloqueios, avisos = list(bloqueios or []), list(avisos or [])
        if mod.bloqueia("outro_cliente"):
            dono = self.modulos.modulo_do_cliente(cli) if cli else ""
            if dono and dono != mod.id:
                bloqueios.append(f"Pedido {ped} é de outro cliente ({self._label(dono)}).")
            elif not dono:
                avisos.append(f"Cliente {cli or '(vazio)'} não reconhecido; confira se o pedido é deste módulo.")
        if not itens:
            bloqueios.append(f"Pedido {ped} sem itens na planilha.")
        return self._montar(mod, ped, itens, pc, cli, bloqueios, avisos, origem="planilha")

    def _montar(self, mod, ped: str, itens: list, pedido_cliente: str, cliente: str,
                bloqueios: list, avisos: list, origem: str = "banco", ajuste: dict | None = None) -> dict:
        """Itens → volumes, tamanhos, bloqueios e campos; guarda como pedido processado do módulo.

        ajuste: {"base", "itens": {posição: qtd}, "motivo"} (ver ajustar). Muda só as quantidades:
        os bloqueios continuam olhando os itens como vieram da origem.
        """
        base = {"itens": itens, "pedido_cliente": pedido_cliente, "cliente": cliente,
                "bloqueios": list(bloqueios), "avisos": list(avisos), "origem": origem}
        originais = itens
        if ajuste:
            itens = ajustes.ajustar_itens(originais, ajuste["base"], ajuste["itens"], _quantidade_item)
            avisos.extend(self._avisos_ajuste(originais, itens))
        meta = mod.meta
        vcfg = meta["volumes"]
        maximo = vcfg["max_por_volume"]
        max_cores = int(meta["zpl"].get("max_cores") or 5)
        cad = self.cadastros.obter(mod.id) if self.cadastros else None
        limite = self._limite(cad, maximo)
        montar = mod.gancho("montar_volumes")
        if montar:
            volumes = list(montar(copy.deepcopy(itens), copy.deepcopy(meta)) or [])
        elif vcfg["modo"] == "grade":
            volumes = montar_grade(itens, maximo, max_cores, vcfg["ordem_tamanhos"], limite)
        elif vcfg["modo"] == "itens":
            volumes = montar_itens(itens, maximo, limite)
        else:
            volumes = montar_unico(itens, vcfg["ordem_tamanhos"])
        numerar(volumes, ped)
        if cad:
            self._aplicar_cadastro(cad, itens, volumes, limite and not montar and vcfg["modo"] != "unico",
                                   maximo, bloqueios, avisos)

        chave = chave_tamanho(vcfg["ordem_tamanhos"])
        tamanhos = sorted({t for v in volumes for g in v["grade"] for t in (g.get("tams") or {})}, key=chave)

        if itens and not volumes:
            bloqueios.append(f"Pedido {ped} sem quantidade a expedir.")
        demais = self._tamanhos_demais(volumes, tamanhos)
        if demais:
            bloqueios.append("Tamanhos demais para a etiqueta (máximo " + str(MAX_TAMANHOS) + " por referência): "
                             + "; ".join(demais) + ".")
        zerados = [l for l in originais if _quantidade_item(l) <= 0]
        if zerados:
            refs = ", ".join(dict.fromkeys(_s(_v(l, "REFERENCIA")) for l in zerados))
            if mod.bloqueia("sem_saldo"):
                bloqueios.append(f"Item(ns) sem saldo a entregar: {refs}.")
            elif not ajuste:
                avisos.append(f"{len(zerados)} item(ns) sem saldo a entregar ficaram de fora ({refs}).")
        if mod.bloqueia("sem_ean"):
            sem = list(dict.fromkeys(f"{_s(_v(l, 'REFERENCIA'))} {_s(_v(l, 'COR'))} {_s(_v(l, 'TAMANHO'))}".strip()
                                     for l in itens if not _s(_v(l, "EAN"))))
            if sem:
                bloqueios.append(f"Item(ns) sem EAN: {', '.join(sem[:10])}{' …' if len(sem) > 10 else ''}.")

        proc = {
            "pedido": ped, "pedido_cliente": pedido_cliente,
            "cliente": cliente, "modulo": mod.id,
            "tamanhos": tamanhos, "volumes": volumes, "itens": itens,
            "total_pecas": sum(_qtd(v.get("total", 0)) for v in volumes),
            "bloqueios": bloqueios, "avisos": avisos, "bases": ajustes.bases_disponiveis(originais),
        }
        if ajuste:
            proc.update(ajuste=ajuste, itens_origem=originais)
        self._gravar_campos(mod, proc)
        base.update(bloqueios_nucleo=list(bloqueios), avisos_nucleo=list(avisos))
        self._conferir(mod, proc)

        with self._lock:
            self._processados[mod.id] = proc
            self._bases[mod.id] = base
        log.info(f"processar ({origem}) {mod.id}/{ped}: {len(volumes)} volume(s), {proc['total_pecas']} peça(s), "
                 f"{len(proc['bloqueios'])} bloqueio(s)")
        return copy.deepcopy(proc)

    @staticmethod
    def _limite(cad, maximo: int):
        """Quantas peças enchem a caixa, por referência e tamanho; None se o cliente não tem esse cadastro."""
        if not cad or not cad.tem_caixas:
            return None
        return lambda ref, tam: cad.capacidade(ref, tam) or maximo

    @staticmethod
    def _aplicar_cadastro(cad, itens: list, volumes: list, usa_caixa: bool, maximo: int, bloqueios: list, avisos: list):
        """Põe em cada linha a referência e a cor do cliente e aponta o que falta cadastrar."""
        for v in volumes:
            ref = (v.get("extra") or {}).get("referencia")
            for g in v["grade"]:
                r, c = cad.do_cliente(g.get("referencia") or g.get("fim") or ref, g.get("cor"))
                g.update({k: x for k, x in (("referencia_cliente", r), ("cor_cliente", c)) if x})
        vai = [l for l in itens if _quantidade_item(l) > 0]

        def lista(cols, falta):
            nomes = dict.fromkeys(" ".join(x for x in (_s(_v(l, c)) for c in cols) if x) for l in vai if falta(l))
            return ", ".join(list(nomes)[:10]) + (" …" if len(nomes) > 10 else "")

        cores = lista(("REFERENCIA", "COR"), lambda l: cad.sem_cliente(_v(l, "REFERENCIA"), _v(l, "COR")))
        if cores:
            (bloqueios if cad.exigir["cores"] else avisos).append(
                f"Sem a cor ou o código do cliente: {cores}. Complete em Cadastros e processe de novo.")
        caixas = usa_caixa and lista(("REFERENCIA", "TAMANHO"),
                                     lambda l: not cad.capacidade(_v(l, "REFERENCIA"), _s(_v(l, "TAMANHO"))))
        if caixas:
            if cad.exigir["caixas"]:
                bloqueios.append(f"Sem quantidade por caixa: {caixas}. Complete em Cadastros e processe de novo.")
            else:
                avisos.append(f"Sem quantidade por caixa: {caixas}. "
                              + (f"Usei o máximo geral de {maximo}." if maximo else "Ficaram sem limite."))

    @staticmethod
    def _conferir(mod, proc: dict):
        """Bloqueios extras do módulo (regras.conferir)."""
        conferir = mod.gancho("conferir")
        if conferir:
            extra = conferir(copy.deepcopy(proc)) or []
            proc["bloqueios"].extend(str(b) for b in extra if str(b).strip())

    # ── ajustes de quem expede ───────────────────────────────────────────
    @staticmethod
    def _avisos_ajuste(originais: list, itens: list) -> list[str]:
        nomes = {"acima": [], "abaixo": []}
        for o, n in zip(originais, itens):
            saldo, q = _quantidade_item(o), _quantidade_item(n)
            if q != saldo:
                nome = " ".join(x for x in (_s(_v(o, c)) for c in ("REFERENCIA", "COR", "TAMANHO")) if x)
                nomes["acima" if q > saldo else "abaixo"].append(f"{nome}: {q} (saldo {saldo})")
        return [f"{len(l)} item(ns) {lado} do saldo a entregar: {'; '.join(l[:5])}{' …' if len(l) > 5 else ''}."
                for lado, l in nomes.items() if l]

    def _base(self, mid: str) -> dict:
        with self._lock:
            return copy.deepcopy(self._bases[mid])

    def ajustar(self, mid, pedido, base="entregar", itens=None, motivo="") -> dict:
        """Remonta o pedido processado com outra quantidade: por base e/ou item a item. Sem banco.

        itens: {posição do item: quantidade}. Base "entregar" sem itens desfaz o ajuste.
        """
        mod = self.modulos.obter(mid)
        atual = self.conferir_atual(mod.id, pedido)
        b = self._base(mod.id)
        if not b["itens"]:
            raise ValueError("O pedido não tem itens para ajustar.")
        ajuste = {"base": base or "entregar", "itens": itens or {}, "motivo": ajustes.limpar_motivo(motivo)}
        novos = ajustes.ajustar_itens(b["itens"], ajuste["base"], ajuste["itens"], _quantidade_item)
        if [_quantidade_item(l) for l in novos] == [_quantidade_item(l) for l in b["itens"]]:
            ajuste = None                              # voltou ao saldo: pedido normal
        elif not any(_quantidade_item(l) for l in novos):
            raise ValueError("Todas as quantidades ficaram zeradas.")
        else:
            ajuste["itens"] = {str(int(i)): ajustes.quantidade(q) for i, q in ajuste["itens"].items()}
        return self._montar(mod, atual["pedido"], b["itens"], b["pedido_cliente"], b["cliente"],
                            b["bloqueios"], b["avisos"], origem=b["origem"], ajuste=ajuste)

    def editar_volumes(self, mid, pedido, edicao, motivo="") -> dict:
        """Troca os volumes do pedido processado (formato em ajustes.editar_volumes). Nada é impresso."""
        mod = self.modulos.obter(mid)
        proc = self.conferir_atual(mod.id, pedido)
        b = self._base(mod.id)
        proc["volumes"] = numerar(ajustes.editar_volumes(proc["volumes"], edicao, proc["tamanhos"]), proc["pedido"])
        proc["total_pecas"] = sum(_qtd(v.get("total", 0)) for v in proc["volumes"])
        proc["edicao"] = {"motivo": ajustes.limpar_motivo(motivo)}
        self._gravar_campos(mod, proc)
        proc["bloqueios"], proc["avisos"] = b["bloqueios_nucleo"], b["avisos_nucleo"]
        esperado = sum(_quantidade_item(l) for l in proc["itens"])
        if proc["total_pecas"] != esperado:
            proc["avisos"].append(f"Os volumes somam {proc['total_pecas']}, mas os itens somam {esperado}.")
        maximo = mod.meta["volumes"]["max_por_volume"]
        limite = self._limite(self.cadastros.obter(mod.id) if self.cadastros else None, maximo)
        if limite and mod.meta["volumes"]["modo"] != "unico":
            cheios, oque = [str(v["vol"]) for v in proc["volumes"] if ocupacao(v, limite) > 1], "da quantidade por caixa"
        else:
            cheios = [str(v["vol"]) for v in proc["volumes"] if maximo and _qtd(v.get("total")) > maximo]
            oque = f"do máximo de {maximo}"
        if cheios:
            proc["avisos"].append(f"Volume(s) acima {oque}: {', '.join(cheios[:10])}.")
        self._conferir(mod, proc)
        with self._lock:
            self._processados[mod.id] = proc
        log.info(f"editar volumes {mod.id}/{proc['pedido']}: {len(proc['volumes'])} volume(s), {proc['total_pecas']} peça(s)")
        return copy.deepcopy(proc)

    def editar_historico(self, mid, pedido, versao, edicao, motivo) -> dict:
        """Corrige volumes já impressos: grava uma versão nova, com motivo. A anterior continua guardada."""
        mod = self.modulos.obter(mid)
        motivo = ajustes.limpar_motivo(motivo)
        if not motivo:
            raise ValueError("Informe o motivo da correção.")
        doc = self.historico.carregar(mod.id, pedido)
        v = self.historico.versao(doc, versao)
        antes = v.get("volumes") or []
        volumes = numerar(ajustes.editar_volumes(antes, edicao, v.get("tamanhos") or []), doc["pedido"])
        if volumes == antes:
            raise ValueError("Nada mudou nos volumes.")
        ped = {"pedido": doc["pedido"], "pedido_cliente": doc.get("pedido_cliente", ""),
               "cliente": doc.get("cliente", ""), "tamanhos": v.get("tamanhos") or [], "volumes": volumes}
        r = self.historico.registrar(mod.id, "edicao", ped, motivo=motivo)
        msg = f"Versão {r['versao']} gravada, com {len(volumes)} volume(s)."
        if len(volumes) != len(antes):
            msg += " A numeração mudou: reimprima todos os volumes."
        return {"ok": True, "msg": msg, "versao": r["versao"], "volumes": len(volumes)}

    @staticmethod
    def _tamanhos_demais(volumes: list, tamanhos: list) -> list[str]:
        """Referências cujo volume teria mais colunas de tamanho do que o motor aceita."""
        saida = []
        for v in volumes:
            if not any(g.get("tams") for g in v.get("grade") or []):
                continue                               # sem grade de tamanhos: não usa as colunas
            n = len((v.get("extra") or {}).get("tamanhos") or tamanhos)
            if n > MAX_TAMANHOS:
                txt = f"{(v.get('extra') or {}).get('referencia') or 'volume ' + str(v.get('vol'))} com {n} tamanhos"
                if txt not in saida:
                    saida.append(txt)
        return saida

    @staticmethod
    def _gravar_campos(mod, proc: dict):
        """Campos que vêm de coluna da consulta ficam no volume (extra.campos): a reimpressão não tem o banco."""
        campos = mod.meta["campos"]
        if not campos or not proc["itens"]:
            return
        cols = set(proc["itens"][0])                   # nome exato: colunas em maiúsculas, chaves do volume em minúsculas
        de_coluna = [c for c in campos if c["origem"] in cols]
        if not de_coluna:
            return
        for v in proc["volumes"]:
            refs = {_s(g.get("referencia") or g.get("fim")) for g in v.get("grade") or []}
            refs = (refs | {_s(v.get("extra", {}).get("referencia"))}) - {""}
            # item zerado não está em volume nenhum; sem referência que bata, vale o pedido inteiro
            linhas = [l for l in proc["itens"] if _s(_v(l, "REFERENCIA")) in refs]
            linhas = [l for l in linhas if _quantidade_item(l) > 0] or linhas or proc["itens"]
            v["extra"]["campos"] = {c["id"]: _valor_comum(linhas, c["origem"]) for c in de_coluna}

    # ── campos da etiqueta ───────────────────────────────────────────────
    def campos(self, mod, volume: dict, pedido: dict) -> dict:
        """Campos padrão + os de modulo.json; regras.campos_etiqueta sobrepõe."""
        extra = volume.get("extra") or {}
        c = {"pedido": _s(pedido.get("pedido")), "pedido_cliente": _s(pedido.get("pedido_cliente")),
             "cliente": _s(pedido.get("cliente")), "vol": volume.get("vol", 1),
             "total_vol": volume.get("total_vol", 1), "total": volume.get("total", 0),
             "volume": f"{volume.get('vol', 1)}/{volume.get('total_vol', 1)}",
             "referencia_cliente": _do_cliente(volume, "referencia"), "cor_cliente": _do_cliente(volume, "cor")}
        guardados = extra.get("campos") or {}
        for campo in mod.meta["campos"]:
            cid, origem = campo["id"], campo["origem"]
            if cid in guardados:
                c[cid] = guardados[cid]
            elif origem in volume and _escalar(volume[origem]):
                c[cid] = volume[origem]
            elif origem in extra and _escalar(extra[origem]):
                c[cid] = extra[origem]
            elif origem in pedido and _escalar(pedido[origem]):
                c[cid] = pedido[origem]
            elif origem in c:
                c[cid] = c[origem]
            else:
                c.setdefault(cid, "")
        gancho = mod.gancho("campos_etiqueta")
        if gancho:
            c.update(gancho(copy.deepcopy(volume), copy.deepcopy(pedido)) or {})
        return {k: ("" if v is None else v) for k, v in c.items()}

    # ── etiquetas ────────────────────────────────────────────────────────
    def _gerar(self, mod, pedido: dict, volumes: list, layout=None) -> list[str]:
        """ZPL de cada volume; qualquer erro interrompe antes de enviar."""
        zpl_etiqueta = self._zpl()
        layout = layout if layout is not None else self.layouts.carregar(mod.id)
        opcoes = dict(mod.meta["zpl"])
        saida = []
        for v in volumes:
            tamanhos = (v.get("extra") or {}).get("tamanhos") or pedido.get("tamanhos") or []
            # na tabela da etiqueta sai a cor do cliente
            na_etiqueta = {**v, "grade": [{**g, "cor": g.get("cor_cliente") or g.get("cor")} for g in v.get("grade") or []]}
            try:
                saida.append(zpl_etiqueta(layout, self.campos(mod, v, pedido), na_etiqueta, list(tamanhos), opcoes))
            except ValueError as e:
                raise ValueError(f"Volume {v.get('vol')}: {e}") from e
        return saida

    def _enviar(self, etiquetas: list[str], copias: int) -> tuple[str, int]:
        if self.impressora is None:
            raise RuntimeError("Nenhuma impressora configurada.")
        texto = "".join(z if z.endswith("\n") else z + "\n" for z in etiquetas for _ in range(copias))
        destino = self.impressora.enviar(texto)
        return str(destino or getattr(self.impressora, "nome", "impressora")), len(etiquetas) * copias

    @staticmethod
    def _escolher(volumes: list, nums) -> list:
        if nums is None:
            return list(volumes)
        quero = sorted({int(n) for n in nums})
        por_vol = {int(v["vol"]): v for v in volumes}
        faltam = [n for n in quero if n not in por_vol]
        if faltam:
            raise ValueError(f"Volume(s) inexistente(s): {faltam}.")
        if not quero:
            raise ValueError("Selecione ao menos um volume.")
        return [por_vol[n] for n in quero]

    def conferir_atual(self, mid, pedido) -> dict:
        """Pedido processado do módulo, se for `pedido`; senão ValueError (ex.: outra aba processou outro)."""
        mod = self.modulos.obter(mid)
        with self._lock:
            atual = copy.deepcopy(self._processados.get(mod.id))
        if not atual:
            raise ValueError("Nenhum pedido processado neste módulo.")
        quero = (_limpar_pedidos([_s(pedido)]) or [_s(pedido)])[0]
        if quero != atual["pedido"]:
            raise ValueError(f"O pedido {_s(pedido)} não é o que está processado ({atual['pedido']}). "
                             "Processe de novo.")
        return atual

    def imprimir(self, mid, volumes=None, pedido=None) -> dict:
        """Imprime o pedido processado do módulo (todos os volumes ou só os escolhidos).

        pedido: se informado, só imprime se for o que está processado (duas abas no mesmo módulo).
        """
        mod = self.modulos.obter(mid)
        if pedido is not None:
            try:
                pedido = self.conferir_atual(mod.id, pedido)
            except ValueError as e:
                return {"ok": False, "erro": str(e), "total": 0}
        else:
            with self._lock:
                pedido = copy.deepcopy(self._processados.get(mod.id))
        if not pedido:
            return {"ok": False, "erro": "Nenhum pedido processado neste módulo.", "total": 0}
        if pedido["bloqueios"]:
            return {"ok": False, "erro": "Pedido bloqueado: " + " ".join(pedido["bloqueios"]),
                    "bloqueios": pedido["bloqueios"], "total": 0}
        try:
            escolhidos = self._escolher(pedido["volumes"], volumes)
            etiquetas = self._gerar(mod, pedido, escolhidos)
            destino, total = self._enviar(etiquetas, mod.meta["copias"])
        except (ValueError, RuntimeError, OSError) as e:
            log.warning(f"imprimir {mod.id}/{pedido['pedido']}: {e}")
            return {"ok": False, "erro": str(e), "total": 0}
        msg = f"{total} etiqueta(s) enviada(s) para {destino}."
        if mod.meta["recursos"].get("historico", True):
            try:
                self.historico.registrar(mod.id, "impressao", pedido,
                                         None if volumes is None else [v["vol"] for v in escolhidos],
                                         motivo=self._motivo_impressao(pedido))
            except Exception as e:
                log.exception("imprimir: histórico não gravado")
                msg += f" ATENÇÃO: histórico não gravado ({e})."
        log.info(f"imprimir {mod.id}/{pedido['pedido']}: {msg}")
        return {"ok": True, "msg": msg, "total": total}

    @staticmethod
    def _motivo_impressao(pedido: dict) -> str:
        """O que o histórico guarda quando o pedido saiu diferente do saldo."""
        partes = []
        if pedido.get("ajuste"):
            base = ajustes.BASES[pedido["ajuste"]["base"]][1].lower()
            partes.append((f"quantidade ajustada (base: {base})", pedido["ajuste"]["motivo"]))
        if pedido.get("edicao"):
            partes.append(("volumes editados", pedido["edicao"]["motivo"]))
        return "; ".join(f"{t}: {m}" if m else t for t, m in partes)

    def reimprimir(self, mid, pedido, versao=None, volumes=None, copias=1, motivo="") -> dict:
        """Reimprime a partir do histórico (layout atual). Sem banco."""
        mod = self.modulos.obter(mid)
        try:
            doc = self.historico.carregar(mod.id, pedido)
            v = self.historico.versao(doc, versao)
            ped = {"pedido": doc.get("pedido", str(pedido)), "pedido_cliente": doc.get("pedido_cliente", ""),
                   "cliente": doc.get("cliente", ""), "modulo": mod.id,
                   "tamanhos": v.get("tamanhos") or [], "volumes": v.get("volumes") or []}
            escolhidos = self._escolher(ped["volumes"], volumes)
            etiquetas = self._gerar(mod, ped, escolhidos)
            destino, total = self._enviar(etiquetas, max(1, min(int(copias or 1), 20)))
        except (LookupError, ValueError, RuntimeError, OSError) as e:
            log.warning(f"reimprimir {mod.id}/{pedido}: {e}")
            return {"ok": False, "erro": str(e).strip("'\""), "total": 0}
        msg = f"{total} etiqueta(s) reenviada(s) para {destino}."
        try:
            self.historico.registrar(mod.id, "reimpressao", ped,
                                     [x["vol"] for x in escolhidos], versao=v["id"],
                                     motivo=ajustes.limpar_motivo(motivo))
        except Exception as e:
            log.exception("reimprimir: histórico não gravado")
            msg += f" ATENÇÃO: reimpressão não registrada ({e})."
        return {"ok": True, "msg": msg, "total": total, "versao": v["id"]}

    # ── teste ────────────────────────────────────────────────────────────
    @staticmethod
    def amostra(meta: dict) -> tuple[dict, dict]:
        """Pedido e volume de amostra para a etiqueta de teste."""
        if meta["volumes"]["modo"] == "grade":
            tamanhos = ["P", "M", "G", "GG"]
            grade = [{"cor": "PRETO", "fim": "", "tams": {"P": 4, "M": 6, "G": 6, "GG": 4}, "tt": 20},
                     {"cor": "BRANCO", "fim": "", "tams": {"P": 2, "M": 4, "G": 4, "GG": 2}, "tt": 12}]
        else:
            tamanhos = []
            grade = [{"cor": "", "fim": "", "referencia": "REF-001", "descricao": "ITEM DE TESTE",
                      "ean": "2000000000015", "unidade": "UN", "tams": {}, "tt": 12}]
        total = sum(g["tt"] for g in grade)
        campos = {c["id"]: str(c.get("amostra") or c["rotulo"]).upper() for c in meta["campos"]}
        volume = {"vol": 1, "total_vol": 3, "pedido": "000000", "grade": grade, "total": total,
                  "extra": {"referencia": "REF-001", "descricao": "ITEM DE TESTE", "campos": campos}}
        pedido = {"pedido": "000000", "pedido_cliente": "TESTE-0001", "cliente": "CLIENTE DE TESTE",
                  "modulo": meta["id"], "tamanhos": tamanhos, "volumes": [volume]}
        return pedido, volume

    def teste(self, mid, layout=None) -> dict:
        """Uma etiqueta de amostra (layout atual ou o informado). Não grava histórico."""
        mod = self.modulos.obter(mid)
        try:
            lay = self.layouts.validar(layout) if layout is not None else None
            pedido, volume = self.amostra(mod.meta)
            etiquetas = self._gerar(mod, pedido, [volume], lay)
            destino, total = self._enviar(etiquetas, 1)
        except (ValueError, RuntimeError, OSError) as e:
            return {"ok": False, "erro": str(e), "total": 0}
        return {"ok": True, "msg": f"Etiqueta de teste enviada para {destino}.", "total": total, "zpl": etiquetas[0]}
