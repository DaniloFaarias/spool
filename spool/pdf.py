"""Romaneio do pedido processado: PDF A4 com reportlab, ou HTML pronto para imprimir sem ele.

reportlab é opcional e só é importado dentro de romaneio().
"""
from __future__ import annotations

import datetime as _dt
import html
import importlib.util
import logging
import re
from pathlib import Path

log = logging.getLogger("spool")

MAX_TENTATIVAS = 1000


def tem_reportlab() -> bool:
    """True se o reportlab estiver instalado (sem importar o pacote inteiro)."""
    try:
        return importlib.util.find_spec("reportlab") is not None
    except (ImportError, ValueError):
        return False


# ── conteúdo comum aos dois formatos ─────────────────────────────────────
def _s(v) -> str:
    return "" if v is None else str(v).strip()


def _n(v) -> int:
    try:
        return int(float(str(v).replace(",", ".")))
    except (TypeError, ValueError):
        return 0


def _e_do_cliente(nosso, dele) -> str:
    """'PRETO' ou, com o de-para do cliente, 'PRETO / 001'."""
    a, b = _s(nosso), _s(dele)
    return f"{a} / {b}" if a and b and a != b else a or b


def _detalhes(volume: dict, ordem_tam: list) -> list[str]:
    """Uma linha de texto por cor (grade) ou por item."""
    pos = {t: i for i, t in enumerate(ordem_tam or [])}
    saida = []
    for g in volume.get("grade") or []:
        tams = g.get("tams") or {}
        tt = _n(g.get("tt"))
        if tams:
            ordem = sorted(tams, key=lambda t: (pos.get(t, len(pos)), str(t)))
            grade = ", ".join(f"{t} {_n(tams[t])}" for t in ordem if _n(tams[t]))
            pre = f"{_s(g.get('fim'))} · " if _s(g.get("fim")) else ""
            saida.append(f"{pre}{_e_do_cliente(g.get('cor'), g.get('cor_cliente')) or '—'}: {grade} = {tt}")
        else:
            partes = [p for p in (_e_do_cliente(g.get("referencia"), g.get("referencia_cliente")), _s(g.get("descricao"))) if p]
            txt = " — ".join(partes) or "Item"
            if _s(g.get("cor")):
                txt += f" · {_e_do_cliente(g.get('cor'), g.get('cor_cliente'))}"
            if _s(g.get("ean")):
                txt += f" · EAN {_s(g.get('ean'))}"
            saida.append(f"{txt} · {tt} {_s(g.get('unidade')) or 'UN'}")
    return saida


def conteudo(pedido: dict, empresa: str = "", agora: _dt.datetime | None = None) -> dict:
    """Pedido processado → dados do romaneio (cabeçalho, linhas por volume e totais)."""
    agora = agora or _dt.datetime.now()
    volumes = list(pedido.get("volumes") or [])
    ordem = list(pedido.get("tamanhos") or [])
    linhas = []
    for i, v in enumerate(volumes, 1):
        extra = v.get("extra") or {}
        linhas.append({
            "vol": f"{v.get('vol', i)}/{v.get('total_vol', len(volumes))}",
            "referencia": _s(extra.get("referencia")),
            "descricao": _s(extra.get("descricao")),
            "detalhes": _detalhes(v, (extra.get("tamanhos") or ordem)),
            "qtd": _n(v.get("total")) or sum(_n(g.get("tt")) for g in v.get("grade") or []),
        })
    pecas = _n(pedido.get("total_pecas")) or sum(l["qtd"] for l in linhas)
    return {
        "empresa": _s(empresa),
        "cliente": _s(pedido.get("cliente")),
        "pedido": _s(pedido.get("pedido")),
        "pedido_cliente": _s(pedido.get("pedido_cliente")),
        "modulo": _s(pedido.get("modulo")),
        "data": agora.strftime("%d/%m/%Y %H:%M"),
        "linhas": linhas,
        "total_volumes": len(linhas),
        "total_pecas": pecas,
    }


def _arquivo(pasta: Path, pedido: str, ext: str, agora: _dt.datetime) -> Path:
    """Reserva romaneio-<pedido>-AAAAMMDD-HHMMSS.<ext> sem sobrescrever (cria o arquivo vazio)."""
    pasta.mkdir(parents=True, exist_ok=True)
    ped = re.sub(r"[^0-9A-Za-z_.\-]", "_", pedido)[:40].strip("._") or "sem-pedido"
    base = f"romaneio-{ped}-{agora.strftime('%Y%m%d-%H%M%S')}"
    for n in range(1, MAX_TENTATIVAS + 1):
        arq = pasta / (f"{base}.{ext}" if n == 1 else f"{base}-{n}.{ext}")
        try:
            with arq.open("x"):
                return arq
        except FileExistsError:
            continue
    raise OSError(f"Não consegui criar o romaneio em {pasta}.")


# ── saída ────────────────────────────────────────────────────────────────
def romaneio(pedido: dict, pasta: Path, empresa: str = "") -> Path:
    """Gera o romaneio do pedido processado. PDF com reportlab; sem ele, HTML. Devolve o caminho."""
    if not isinstance(pedido, dict) or not _s(pedido.get("pedido")):
        raise ValueError("Pedido processado inválido.")
    agora = _dt.datetime.now()
    dados = conteudo(pedido, empresa, agora)
    pasta = Path(pasta)
    if tem_reportlab():
        arq = _arquivo(pasta, dados["pedido"], "pdf", agora)
        try:
            _pdf(dados, arq)
            log.info(f"romaneio PDF: {arq}")
            return arq
        except ImportError:
            arq.unlink(missing_ok=True)
            log.warning("reportlab indisponível; romaneio em HTML")
        except Exception:
            arq.unlink(missing_ok=True)
            raise
    arq = _arquivo(pasta, dados["pedido"], "html", agora)
    arq.write_text(_html(dados), encoding="utf-8")
    log.info(f"romaneio HTML: {arq}")
    return arq


def _pdf(d: dict, arq: Path):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import cm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    def esc(t) -> str:
        return html.escape(str(t), quote=False)

    est = getSampleStyleSheet()
    titulo = ParagraphStyle("tit", parent=est["Title"], fontName="Helvetica-Bold", fontSize=17,
                            alignment=0, spaceAfter=2, textColor=colors.HexColor("#1f2937"))
    sub = ParagraphStyle("sub", parent=est["Normal"], fontName="Helvetica", fontSize=9,
                         textColor=colors.HexColor("#6b7280"), spaceAfter=10)
    rot = ParagraphStyle("rot", parent=est["Normal"], fontName="Helvetica", fontSize=7.5,
                         textColor=colors.HexColor("#6b7280"), leading=9)
    val = ParagraphStyle("val", parent=est["Normal"], fontName="Helvetica-Bold", fontSize=11, leading=13)
    cel = ParagraphStyle("cel", parent=est["Normal"], fontName="Helvetica", fontSize=8.5, leading=10.5)
    cel_b = ParagraphStyle("celb", parent=cel, fontName="Helvetica-Bold")

    doc = SimpleDocTemplate(str(arq), pagesize=A4, leftMargin=1.5 * cm, rightMargin=1.5 * cm,
                            topMargin=1.4 * cm, bottomMargin=1.4 * cm,
                            title=f"Romaneio {d['pedido']}", author=d["empresa"] or "Spool")
    largura = A4[0] - 3 * cm
    hist = [Paragraph(esc(d["empresa"] or "Romaneio de expedição"), titulo),
            Paragraph(esc(f"Romaneio de expedição · emitido em {d['data']}"), sub)]

    def bloco(r, v):
        return [Paragraph(esc(r), rot), Paragraph(esc(v or "—"), val)]
    cab = Table([[bloco("CLIENTE", d["cliente"]), bloco("PEDIDO", d["pedido"]),
                  bloco("PEDIDO DO CLIENTE", d["pedido_cliente"]), bloco("DATA", d["data"])]],
                colWidths=[largura * 0.37, largura * 0.17, largura * 0.24, largura * 0.22])
    cab.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 0.6, colors.HexColor("#9ca3af")),
        ("INNERGRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#d1d5db")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ]))
    hist += [cab, Spacer(1, 0.5 * cm)]

    dados = [[Paragraph(f"<b>{t}</b>", cel) for t in ("Vol.", "Referência / descrição", "Cores e tamanhos / itens", "Qtd.")]]
    for l in d["linhas"]:
        refdesc = esc(l["referencia"]) + (f"<br/>{esc(l['descricao'])}" if l["descricao"] else "")
        dados.append([Paragraph(esc(l["vol"]), cel_b), Paragraph(refdesc or "—", cel),
                      Paragraph("<br/>".join(esc(x) for x in l["detalhes"]) or "—", cel),
                      Paragraph(str(l["qtd"]), cel_b)])
    dados.append([Paragraph("", cel), Paragraph("<b>Total</b>", cel),
                  Paragraph(esc(f"{d['total_volumes']} volume(s)"), cel_b),
                  Paragraph(str(d["total_pecas"]), cel_b)])
    tab = Table(dados, colWidths=[largura * 0.09, largura * 0.27, largura * 0.52, largura * 0.12], repeatRows=1)
    tab.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e5e7eb")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -2), [colors.white, colors.HexColor("#f9fafb")]),
        ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#f3f4f6")),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#d1d5db")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("ALIGN", (3, 0), (3, -1), "RIGHT"),
        ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    hist += [tab, Spacer(1, 0.6 * cm)]

    tot = Table([[bloco("TOTAL DE VOLUMES", str(d["total_volumes"])), bloco("TOTAL DE PEÇAS", str(d["total_pecas"]))]],
                colWidths=[largura * 0.25, largura * 0.25], hAlign="LEFT")
    tot.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.6, colors.HexColor("#9ca3af")),
                             ("INNERGRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#d1d5db")),
                             ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
    hist += [tot, Spacer(1, 1.4 * cm)]

    vazio = Paragraph("", rot)
    assin = Table([["", "", "", "", ""],
                   [Paragraph("Conferente", rot), vazio, Paragraph("Assinatura", rot), vazio, Paragraph("Data", rot)]],
                  colWidths=[largura * 0.36, largura * 0.06, largura * 0.36, largura * 0.06, largura * 0.16],
                  rowHeights=[0.9 * cm, None])
    assin.setStyle(TableStyle([("LINEBELOW", (c, 0), (c, 0), 0.6, colors.black) for c in (0, 2, 4)]
                              + [("LEFTPADDING", (0, 0), (-1, -1), 0)]))
    hist.append(assin)

    def rodape(canvas, doc_):
        canvas.saveState()
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(colors.HexColor("#9ca3af"))
        canvas.drawString(1.5 * cm, 0.8 * cm, f"Pedido {d['pedido']} · gerado pelo Spool em {d['data']}")
        canvas.drawRightString(A4[0] - 1.5 * cm, 0.8 * cm, f"Página {doc_.page}")
        canvas.restoreState()

    doc.build(hist, onFirstPage=rodape, onLaterPages=rodape)


def _html(d: dict) -> str:
    e = html.escape
    linhas = []
    for l in d["linhas"]:
        ref = f"<strong>{e(l['referencia'])}</strong>" if l["referencia"] else "—"
        if l["descricao"]:
            ref += f"<br><span class='desc'>{e(l['descricao'])}</span>"
        det = "<br>".join(e(x) for x in l["detalhes"]) or "—"
        linhas.append(f"<tr><td class='vol'>{e(l['vol'])}</td><td>{ref}</td><td>{det}</td>"
                      f"<td class='num'>{l['qtd']}</td></tr>")
    titulo = e(d["empresa"] or "Romaneio de expedição")
    return f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<title>Romaneio {e(d['pedido'])}</title>
<style>
  @page {{ size: A4; margin: 14mm 15mm; }}
  * {{ box-sizing: border-box; }}
  body {{ font-family: "Segoe UI", Arial, sans-serif; color: #1f2937; margin: 0; padding: 24px; font-size: 12px; }}
  .folha {{ max-width: 180mm; margin: 0 auto; }}
  h1 {{ font-size: 22px; margin: 0 0 2px; }}
  .sub {{ color: #6b7280; margin: 0 0 14px; }}
  .cab, .tot {{ display: grid; border: 1px solid #9ca3af; margin-bottom: 16px; }}
  .cab {{ grid-template-columns: 37fr 17fr 24fr 22fr; }}
  .tot {{ grid-template-columns: 1fr 1fr; width: 50%; }}
  .cab div, .tot div {{ padding: 6px 8px; border-right: 1px solid #d1d5db; }}
  .cab div:last-child, .tot div:last-child {{ border-right: 0; }}
  .rot {{ display: block; font-size: 9px; color: #6b7280; text-transform: uppercase; letter-spacing: .04em; }}
  .val {{ font-size: 14px; font-weight: 700; }}
  table {{ width: 100%; border-collapse: collapse; margin-bottom: 16px; }}
  th, td {{ border: 1px solid #d1d5db; padding: 5px 7px; vertical-align: top; text-align: left; }}
  thead th {{ background: #e5e7eb; }}
  tbody tr:nth-child(even) {{ background: #f9fafb; }}
  tfoot td {{ background: #f3f4f6; font-weight: 700; }}
  thead {{ display: table-header-group; }}
  tr {{ page-break-inside: avoid; }}
  .vol {{ font-weight: 700; white-space: nowrap; width: 9%; }}
  .num {{ text-align: right; font-weight: 700; width: 10%; }}
  .desc {{ color: #4b5563; }}
  .assin {{ display: grid; grid-template-columns: 38fr 38fr 24fr; gap: 24px; margin-top: 48px; }}
  .assin div {{ border-top: 1px solid #000; padding-top: 4px; font-size: 10px; color: #6b7280; }}
  .rodape {{ margin-top: 24px; font-size: 9px; color: #9ca3af; }}
  .acoes {{ text-align: right; margin-bottom: 12px; }}
  .acoes button {{ font: inherit; padding: 6px 14px; cursor: pointer; }}
  @media print {{
    body {{ padding: 0; }}
    .acoes {{ display: none; }}
    tbody tr:nth-child(even), thead th, tfoot td {{ -webkit-print-color-adjust: exact; print-color-adjust: exact; }}
  }}
</style>
</head>
<body>
<div class="folha">
  <div class="acoes"><button onclick="window.print()">Imprimir</button></div>
  <h1>{titulo}</h1>
  <p class="sub">Romaneio de expedição · emitido em {e(d['data'])}</p>
  <div class="cab">
    <div><span class="rot">Cliente</span><span class="val">{e(d['cliente'] or '—')}</span></div>
    <div><span class="rot">Pedido</span><span class="val">{e(d['pedido'])}</span></div>
    <div><span class="rot">Pedido do cliente</span><span class="val">{e(d['pedido_cliente'] or '—')}</span></div>
    <div><span class="rot">Data</span><span class="val">{e(d['data'])}</span></div>
  </div>
  <table>
    <thead><tr><th>Vol.</th><th>Referência / descrição</th><th>Cores e tamanhos / itens</th><th class="num">Qtd.</th></tr></thead>
    <tbody>
{chr(10).join(linhas)}
    </tbody>
    <tfoot><tr><td></td><td>Total</td><td>{d['total_volumes']} volume(s)</td><td class="num">{d['total_pecas']}</td></tr></tfoot>
  </table>
  <div class="tot">
    <div><span class="rot">Total de volumes</span><span class="val">{d['total_volumes']}</span></div>
    <div><span class="rot">Total de peças</span><span class="val">{d['total_pecas']}</span></div>
  </div>
  <div class="assin"><div>Conferente</div><div>Assinatura</div><div>Data</div></div>
  <p class="rodape">Pedido {e(d['pedido'])} · gerado pelo Spool em {e(d['data'])}</p>
</div>
</body>
</html>
"""
