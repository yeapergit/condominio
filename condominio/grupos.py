"""Despesas de grupo (ex.: garagem por piso) com contadores próprios e acerto anual.

Regras (garagem do condomínio):
- cada grupo tem a sua fatura; o condomínio paga-a mensalmente (sai da caixa como qualquer despesa);
- o consumo de cada contador próprio (ex.: carregador de carro elétrico) é cobrado só à fração dona
  e descontado ao total da fatura: em euros, se a fatura o separa, ou kWh × preço médio da fatura;
- o resto é dividido por permilagem entre as frações do grupo (incluindo a dona do contador);
- no fim do ano, o fecho gera uma quota de acerto por fração com o total do ano.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from .finance import periodo_label, repartir_por_permilagem
from .models import Despesa, FechoGrupo, Fracao, Grupo, Quota, db


@dataclass
class Reparticao:
    """Como uma fatura de grupo se divide pelas frações."""

    total: int
    contadores: dict[int, int] = field(default_factory=dict)   # fracao_id -> cêntimos dos contadores próprios
    partilhado: dict[int, int] = field(default_factory=dict)   # fracao_id -> parte por permilagem
    preco_kwh: Decimal | None = None

    @property
    def por_fracao(self) -> dict[int, int]:
        out = defaultdict(int)
        for d in (self.contadores, self.partilhado):
            for fid, v in d.items():
                out[fid] += v
        return dict(out)

    @property
    def restante(self) -> int:
        return self.total - sum(self.contadores.values())


def preco_medio_kwh(despesa: Despesa) -> Decimal | None:
    if not despesa.kwh_total or Decimal(despesa.kwh_total) <= 0:
        return None
    return Decimal(despesa.valor_cents) / Decimal(despesa.kwh_total)  # cêntimos por kWh


def valor_consumo(consumo, preco: Decimal | None) -> int:
    """Cêntimos de um consumo de contador."""
    if consumo.valor_cents is not None:
        return consumo.valor_cents
    if consumo.kwh is None:
        return 0
    if preco is None:
        raise ValueError("Indique os kWh totais da fatura para calcular o preço médio do kWh")
    return int((Decimal(consumo.kwh) * preco).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def repartir_despesa(despesa: Despesa) -> Reparticao:
    if despesa.grupo is None:
        raise ValueError("A despesa não pertence a nenhum grupo")
    preco = preco_medio_kwh(despesa)
    rep = Reparticao(total=despesa.valor_cents, preco_kwh=preco)
    for c in despesa.consumos:
        v = valor_consumo(c, preco)
        if v:
            rep.contadores[c.contador.fracao_id] = rep.contadores.get(c.contador.fracao_id, 0) + v
    if rep.restante < 0:
        raise ValueError("O consumo dos contadores próprios é maior do que o valor da fatura")
    rep.partilhado = repartir_por_permilagem(rep.restante, despesa.grupo.fracoes) if despesa.grupo.fracoes else {}
    return rep


def validar_despesa_grupo(despesa: Despesa) -> None:
    """Lança ValueError se a despesa de grupo não puder ser repartida."""
    if despesa.grupo is not None:
        if not despesa.grupo.fracoes:
            raise ValueError("O grupo não tem frações associadas")
        repartir_despesa(despesa)


# ---------- previsão e fecho anual ----------

@dataclass
class LinhaPrevisao:
    fracao: Fracao
    acumulado: int = 0          # total já imputado no ano
    contadores: int = 0         # dos quais, contadores próprios
    projecao: int = 0           # estimativa para o ano inteiro


@dataclass
class Previsao:
    grupo: Grupo
    ano: int
    linhas: list[LinhaPrevisao]
    meses: int                  # meses do ano com faturas registadas
    total: int
    fecho: FechoGrupo | None

    @property
    def projecao_total(self) -> int:
        return sum(linha.projecao for linha in self.linhas)


def despesas_do_ano(grupo: Grupo, ano: int) -> list[Despesa]:
    return (Despesa.query.filter(Despesa.grupo_id == grupo.id, Despesa.data >= date(ano, 1, 1),
                                 Despesa.data <= date(ano, 12, 31)).order_by(Despesa.data).all())


def previsao(grupo: Grupo, ano: int) -> Previsao:
    despesas = despesas_do_ano(grupo, ano)
    linhas = {f.id: LinhaPrevisao(f) for f in grupo.fracoes}
    meses = set()
    for d in despesas:
        meses.add((d.data.year, d.data.month))
        rep = repartir_despesa(d)
        for fid, v in rep.por_fracao.items():
            if fid not in linhas:  # fração com contador mas que já saiu do grupo
                linhas[fid] = LinhaPrevisao(db.session.get(Fracao, fid))
            linhas[fid].acumulado += v
        for fid, v in rep.contadores.items():
            linhas[fid].contadores += v
    n = len(meses)
    fecho = FechoGrupo.query.filter_by(grupo_id=grupo.id, ano=ano).first()
    for linha in linhas.values():
        # Ano fechado ou completo: o valor é o real. Senão, projeta pela média mensal.
        linha.projecao = linha.acumulado if fecho or n >= 12 or n == 0 else round(linha.acumulado / n * 12)
    ordenadas = sorted(linhas.values(), key=lambda linha: linha.fracao.codigo)
    return Previsao(grupo, ano, ordenadas, n, sum(d.valor_cents for d in despesas), fecho)


def previsoes_da_fracao(fracao_ids: list[int], ano: int) -> list[tuple[Previsao, LinhaPrevisao]]:
    """Para a área do condómino: a sua linha em cada grupo a que pertence."""
    out = []
    for g in Grupo.query.order_by(Grupo.nome).all():
        p = previsao(g, ano)
        for linha in p.linhas:
            if linha.fracao.id in fracao_ids:
                out.append((p, linha))
    return out


def fechar_ano(grupo: Grupo, ano: int, vencimento: date) -> FechoGrupo:
    if FechoGrupo.query.filter_by(grupo_id=grupo.id, ano=ano).first():
        raise ValueError(f"O ano {ano} do grupo {grupo.nome} já está fechado")
    p = previsao(grupo, ano)
    if not p.total:
        raise ValueError(f"Não há despesas de {grupo.nome} em {ano}")
    fecho = FechoGrupo(grupo_id=grupo.id, ano=ano)
    db.session.add(fecho)
    db.session.flush()
    periodo = f"{ano:04d}-12"
    for linha in p.linhas:
        if linha.acumulado <= 0:
            continue
        desc = f"{grupo.nome} · acerto {ano}"
        if linha.contadores:
            desc += f" (inclui contador próprio: {linha.contadores / 100:.2f} €)".replace(".", ",")
        db.session.add(Quota(fracao_id=linha.fracao.id, periodo=periodo, tipo="rateio", descricao=desc[:200],
                             valor_cents=linha.acumulado, vencimento=vencimento, fecho_id=fecho.id))
    db.session.commit()
    return fecho


def anular_fecho(fecho: FechoGrupo) -> None:
    for q in list(fecho.quotas):
        db.session.delete(q)
    db.session.delete(fecho)
    db.session.commit()


def mes_label(d: date) -> str:
    return periodo_label(f"{d.year:04d}-{d.month:02d}")
