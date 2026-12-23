"""Cálculos financeiros: caixa, dívidas, conta corrente e emissão de quotas."""
from __future__ import annotations

import calendar
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from sqlalchemy import func

from .models import METODOS_PAGAMENTO, TIPOS_QUOTA, Condominio, Despesa, Fracao, Pagamento, Quota, db


# ---------- utilitários de dinheiro ----------

def parse_euros(texto: str | None, *, permitir_zero: bool = False, permitir_negativo: bool = False) -> int:
    """'1.234,56' / '1234.56' / '12' -> cêntimos. Por omissão exige um valor > 0."""
    if texto is None or not str(texto).strip():
        raise ValueError("Valor em falta")
    t = str(texto).strip().replace("€", "").replace(" ", "").replace("\u00a0", "").replace("\u202f", "")
    try:
        d = parse_decimal_pt(t)
    except InvalidOperation as exc:
        raise ValueError("Valor inválido") from exc
    if not d.is_finite() or abs(d) > Decimal("100000000"):
        raise ValueError("Valor inválido")
    cents = int((d * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    if cents < 0 and not permitir_negativo:
        raise ValueError("O valor não pode ser negativo")
    if cents == 0 and not permitir_zero:
        raise ValueError("O valor tem de ser positivo")
    return cents


_MILHARES = re.compile(r"-?\d{1,3}(\.\d{3})+")


def parse_decimal_pt(t: str) -> Decimal:
    """Número em formato português ou internacional: '1.234,5', '1234,5', '1234.5' e '1.500' (= 1500)."""
    t = t.strip()
    if "," in t:
        t = t.replace(".", "").replace(",", ".")
    elif _MILHARES.fullmatch(t):  # só pontos a separar grupos de 3 dígitos: separador de milhares
        t = t.replace(".", "")
    return Decimal(t)


def fmt_euros(cents: int | None) -> str:
    cents = cents or 0
    neg = cents < 0
    cents = abs(cents)
    inteiro, dec = divmod(cents, 100)
    s = f"{inteiro:,}".replace(",", "\u202f")  # espaço fino inquebrável
    return f"{'-' if neg else ''}{s},{dec:02d}\u00a0€"


def periodo_label(periodo: str) -> str:
    meses = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"]
    ano, mes = periodo.split("-")
    return f"{meses[int(mes) - 1]} {ano[2:]}"


def ultimos_periodos(n: int, ate: date | None = None) -> list[str]:
    ate = ate or date.today()
    y, m = ate.year, ate.month
    out = []
    for _ in range(n):
        out.append(f"{y:04d}-{m:02d}")
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    return list(reversed(out))


# ---------- saldos ----------

_DATA_CAIXA = func.coalesce(Despesa.data_pagamento, Despesa.data)


def _soma(col, *filtros) -> int:
    return int(db.session.query(func.coalesce(func.sum(col), 0)).filter(*filtros).scalar() or 0)


def saldo_caixa(ate: date | None = None) -> int:
    cond = Condominio.get()
    ate = ate or date.today()
    recebido = _soma(Pagamento.valor_cents, Pagamento.data <= ate)
    gasto = _soma(Despesa.valor_cents, Despesa.pago.is_(True), _DATA_CAIXA <= ate)
    return cond.saldo_inicial_cents + recebido - gasto


def despesas_por_pagar() -> int:
    return _soma(Despesa.valor_cents, Despesa.pago.is_(False))


@dataclass
class SaldoFracao:
    fracao: Fracao
    emitido: int  # quotas vencidas
    pago: int
    vencido_desde: date | None

    @property
    def divida(self) -> int:
        """> 0 deve; < 0 tem crédito."""
        return self.emitido - self.pago


def saldos_fracoes(hoje: date | None = None) -> list[SaldoFracao]:
    hoje = hoje or date.today()
    emit = dict(
        db.session.query(Quota.fracao_id, func.sum(Quota.valor_cents))
        .filter(Quota.vencimento <= hoje)
        .group_by(Quota.fracao_id)
        .all()
    )
    pago = dict(
        db.session.query(Pagamento.fracao_id, func.sum(Pagamento.valor_cents))
        .group_by(Pagamento.fracao_id)
        .all()
    )
    out = []
    for f in Fracao.query.order_by(Fracao.codigo).all():
        e, p = int(emit.get(f.id, 0) or 0), int(pago.get(f.id, 0) or 0)
        out.append(SaldoFracao(f, e, p, _vencido_desde(f.id, p, hoje) if e > p else None))
    return out


def _vencido_desde(fracao_id: int, pago: int, hoje: date) -> date | None:
    """Data de vencimento da quota mais antiga que os pagamentos ainda não cobrem (FIFO)."""
    restante = pago
    for q in (
        Quota.query.filter(Quota.fracao_id == fracao_id, Quota.vencimento <= hoje)
        .order_by(Quota.vencimento, Quota.id)
        .all()
    ):
        if restante >= q.valor_cents:
            restante -= q.valor_cents
        else:
            return q.vencimento
    return None


def conta_corrente(fracao_ids: list[int]) -> list[dict]:
    """Movimentos (quotas a débito, pagamentos a crédito) com saldo acumulado, mais recentes primeiro."""
    movs = []
    for q in Quota.query.filter(Quota.fracao_id.in_(fracao_ids)).all():
        movs.append({
            "data": q.vencimento, "fracao": q.fracao.codigo, "descricao": q.descricao,
            "debito": q.valor_cents, "credito": 0, "tipo": "quota", "ordem": 0,
        })
    for p in Pagamento.query.filter(Pagamento.fracao_id.in_(fracao_ids)).all():
        movs.append({
            "data": p.data, "fracao": p.fracao.codigo,
            "descricao": f"Pagamento ({METODOS_PAGAMENTO.get(p.metodo, p.metodo)})"
                         + (f" · {p.referencia}" if p.referencia else ""),
            "debito": 0, "credito": p.valor_cents, "tipo": "pagamento", "ordem": 1,
        })
    hoje = date.today()
    movs.sort(key=lambda m: (m["data"], m["ordem"]))
    saldo = 0
    for m in movs:
        m["futuro"] = m["tipo"] == "quota" and m["data"] > hoje
        if m["futuro"]:
            m["saldo"] = None  # quotas a vencer não entram no saldo (coerente com "em dia"/"em dívida")
            continue
        saldo += m["debito"] - m["credito"]
        m["saldo"] = saldo
    movs.reverse()
    # quotas a vencer primeiro, depois o histórico (mais recente primeiro)
    return [m for m in movs if m["futuro"]] + [m for m in movs if not m["futuro"]]


# ---------- séries para dashboards ----------

def serie_mensal(n: int = 12) -> dict:
    periodos = ultimos_periodos(n)
    receitas = defaultdict(int)
    despesas = defaultdict(int)
    for data, v in db.session.query(Pagamento.data, Pagamento.valor_cents).all():
        receitas[f"{data.year:04d}-{data.month:02d}"] += v
    for data, v in db.session.query(_DATA_CAIXA, Despesa.valor_cents).filter(Despesa.pago.is_(True)).all():
        despesas[f"{data.year:04d}-{data.month:02d}"] += v

    saldos = []
    for p in periodos:
        y, m = map(int, p.split("-"))
        saldos.append(saldo_caixa(date(y, m, calendar.monthrange(y, m)[1])))
    return {
        "labels": [periodo_label(p) for p in periodos],
        "receitas": [receitas[p] / 100 for p in periodos],
        "despesas": [despesas[p] / 100 for p in periodos],
        "saldo": [s / 100 for s in saldos],
    }


def despesas_por_categoria(ano: int) -> list[tuple[str, int]]:
    rows = (
        db.session.query(Despesa.categoria, func.sum(Despesa.valor_cents))
        .filter(Despesa.data >= date(ano, 1, 1), Despesa.data <= date(ano, 12, 31))
        .group_by(Despesa.categoria)
        .order_by(func.sum(Despesa.valor_cents).desc())
        .all()
    )
    return [(c, int(v)) for c, v in rows]


def totais_ano(ano: int) -> dict:
    ini, fim = date(ano, 1, 1), date(ano, 12, 31)
    hoje = min(date.today(), fim)
    emitido = _soma(Quota.valor_cents, Quota.vencimento >= ini, Quota.vencimento <= hoje)
    recebido = _soma(Pagamento.valor_cents, Pagamento.data >= ini, Pagamento.data <= fim)
    despesas = _soma(Despesa.valor_cents, Despesa.data >= ini, Despesa.data <= fim)
    fr = _soma(Quota.valor_cents, Quota.tipo == "fundo_reserva", Quota.vencimento >= ini, Quota.vencimento <= hoje)
    return {
        "emitido": emitido,
        "recebido": recebido,
        "despesas": despesas,
        "taxa_cobranca": taxa_cobranca(ano),
        "fundo_reserva": fr,
    }


def taxa_cobranca(ano: int) -> int:
    """% das quotas vencidas no ano que já estão pagas.

    Os pagamentos abatem primeiro as quotas mais antigas, por isso a dívida de cada fração está
    nas quotas mais recentes: a parte em aberto do ano é min(dívida, emitido no ano).
    """
    ini = date(ano, 1, 1)
    hoje = min(date.today(), date(ano, 12, 31))
    emit_ano = dict(
        db.session.query(Quota.fracao_id, func.sum(Quota.valor_cents))
        .filter(Quota.vencimento >= ini, Quota.vencimento <= hoje)
        .group_by(Quota.fracao_id).all()
    )
    total = sum(int(v) for v in emit_ano.values())
    if not total:
        return 100
    em_aberto = sum(min(max(s.divida, 0), int(emit_ano.get(s.fracao.id, 0) or 0)) for s in saldos_fracoes(hoje))
    return round(100 * (total - em_aberto) / total)


# ---------- emissão de quotas ----------

def repartir_por_permilagem(total_cents: int, fracoes: list[Fracao]) -> dict[int, int]:
    """Divide um valor pela permilagem, com o método do maior resto para que a soma bata certo ao cêntimo."""
    soma_perm = sum(f.permilagem for f in fracoes) or 1
    brutos = {f.id: Decimal(total_cents) * f.permilagem / soma_perm for f in fracoes}
    base = {fid: int(v) for fid, v in brutos.items()}
    falta = total_cents - sum(base.values())
    for fid in sorted(brutos, key=lambda k: brutos[k] - base[k], reverse=True)[:falta]:
        base[fid] += 1
    return base


def vencimento_para(periodo: str, dia: int) -> date:
    y, m = map(int, periodo.split("-"))
    return date(y, m, min(dia, calendar.monthrange(y, m)[1]))


def emitir_quotas_mensais(periodo: str) -> int:
    """Emite quota ordinária + fundo de reserva do mês para todas as frações. Devolve nº de quotas criadas."""
    cond = Condominio.get()
    fracoes = Fracao.query.all()
    if not fracoes or cond.orcamento_anual_cents <= 0:
        return 0
    mensal = round(cond.orcamento_anual_cents / 12)
    fr_mensal = round(mensal * cond.fundo_reserva_pct / 100)
    venc = vencimento_para(periodo, cond.dia_vencimento)
    criadas = 0
    for tipo, total in (("ordinaria", mensal), ("fundo_reserva", fr_mensal)):
        if total <= 0:
            continue
        desc = f"{TIPOS_QUOTA[tipo]} {periodo_label(periodo)}"
        for fid, valor in repartir_por_permilagem(total, fracoes).items():
            existe = Quota.query.filter_by(fracao_id=fid, periodo=periodo, tipo=tipo).first()
            if existe or valor <= 0:
                continue
            db.session.add(Quota(fracao_id=fid, periodo=periodo, tipo=tipo, descricao=desc,
                                 valor_cents=valor, vencimento=venc))
            criadas += 1
    db.session.commit()
    return criadas


def emitir_quota_extra(descricao: str, total_cents: int, vencimento: date) -> int:
    fracoes = Fracao.query.all()
    periodo = f"{vencimento.year:04d}-{vencimento.month:02d}"
    criadas = 0
    for fid, valor in repartir_por_permilagem(total_cents, fracoes).items():
        if Quota.query.filter_by(fracao_id=fid, periodo=periodo, tipo="extra", descricao=descricao).first():
            continue
        db.session.add(Quota(fracao_id=fid, periodo=periodo, tipo="extra", descricao=descricao,
                             valor_cents=valor, vencimento=vencimento))
        criadas += 1
    db.session.commit()
    return criadas
