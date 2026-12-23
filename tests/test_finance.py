"""Testes da lógica financeira com dados controlados (base de dados vazia em cada teste)."""
from datetime import date

import pytest

from condominio import finance
from condominio.models import Despesa, Fracao, Pagamento, Quota, db

from .conftest import configurar, dias, make_fracao


def quota(f, valor, venc, tipo="ordinaria", periodo=None, desc=None):
    q = Quota(fracao_id=f.id, valor_cents=valor, vencimento=venc, tipo=tipo,
              periodo=periodo or venc.strftime("%Y-%m"), descricao=desc or f"Quota {venc.isoformat()} {tipo}")
    db.session.add(q)
    db.session.commit()
    return q


def pagamento(f, valor, data=None):
    db.session.add(Pagamento(fracao_id=f.id, valor_cents=valor, data=data or date.today(), metodo="mbway"))
    db.session.commit()


def despesa(valor, data=None, pago=True, data_pagamento=None, categoria="Limpeza"):
    db.session.add(Despesa(valor_cents=valor, data=data or date.today(), pago=pago,
                           data_pagamento=data_pagamento, categoria=categoria, descricao="x"))
    db.session.commit()


def saldo_de(f):
    return next(s for s in finance.saldos_fracoes() if s.fracao.id == f.id)


class TestSaldoCaixa:
    def test_comeca_no_saldo_inicial(self, app):
        configurar(saldo_inicial=50_000)
        assert finance.saldo_caixa() == 50_000

    def test_saldo_inicial_negativo(self, app):
        configurar(saldo_inicial=-1_000)
        assert finance.saldo_caixa() == -1_000

    def test_pagamentos_entram_despesas_pagas_saem(self, app):
        configurar(saldo_inicial=10_000)
        f = make_fracao()
        pagamento(f, 5_000)
        despesa(2_000)
        despesa(9_999, pago=False)  # por pagar: não sai da caixa
        assert finance.saldo_caixa() == 13_000
        assert finance.despesas_por_pagar() == 9_999

    def test_movimentos_futuros_nao_contam(self, app):
        f = make_fracao()
        pagamento(f, 5_000, dias(10))
        despesa(1_000, dias(5))
        assert finance.saldo_caixa() == 0

    def test_usa_data_de_pagamento_da_despesa(self, app):
        despesa(3_000, data=dias(-30), data_pagamento=dias(-1))
        assert finance.saldo_caixa(dias(-10)) == 0  # ainda não tinha saído
        assert finance.saldo_caixa() == -3_000

    def test_saldo_historico(self, app):
        f = make_fracao()
        pagamento(f, 1_000, date(2026, 1, 15))
        pagamento(f, 2_000, date(2026, 3, 15))
        assert finance.saldo_caixa(date(2026, 2, 28)) == 1_000
        assert finance.saldo_caixa(date(2026, 3, 31)) == 3_000


class TestSaldoFracao:
    def test_sem_movimentos_esta_em_dia(self, app):
        f = make_fracao()
        s = saldo_de(f)
        assert s.divida == 0 and s.vencido_desde is None

    def test_quota_vencida_por_pagar(self, app):
        f = make_fracao()
        quota(f, 10_000, dias(-5))
        s = saldo_de(f)
        assert s.divida == 10_000 and s.vencido_desde == dias(-5)

    def test_quota_a_vencer_nao_e_divida(self, app):
        f = make_fracao()
        quota(f, 10_000, dias(5))
        assert saldo_de(f).divida == 0

    def test_pagamento_a_mais_fica_credito(self, app):
        f = make_fracao()
        quota(f, 10_000, dias(-5))
        pagamento(f, 15_000)
        assert saldo_de(f).divida == -5_000

    def test_vencido_desde_segue_fifo(self, app):
        f = make_fracao()
        quota(f, 100, dias(-90))
        quota(f, 100, dias(-60))
        quota(f, 100, dias(-30))
        pagamento(f, 150)  # paga a 1.ª e metade da 2.ª
        s = saldo_de(f)
        assert s.divida == 150
        assert s.vencido_desde == dias(-60)

    def test_fracoes_independentes(self, app):
        a, b = make_fracao("A"), make_fracao("B")
        quota(a, 1_000, dias(-1))
        pagamento(b, 500)
        assert saldo_de(a).divida == 1_000
        assert saldo_de(b).divida == -500


class TestContaCorrente:
    def test_saldo_acumulado_e_ordem(self, app):
        f = make_fracao()
        quota(f, 1_000, dias(-40))
        pagamento(f, 1_000, dias(-35))
        quota(f, 1_000, dias(-10))
        movs = finance.conta_corrente([f.id])
        assert [m["saldo"] for m in movs] == [1_000, 0, 1_000]  # mais recente primeiro
        assert movs[0]["tipo"] == "quota" and movs[1]["tipo"] == "pagamento"

    def test_quotas_a_vencer_aparecem_primeiro_sem_saldo(self, app):
        f = make_fracao()
        quota(f, 1_000, dias(-10))
        pagamento(f, 1_000, dias(-9))
        quota(f, 1_000, dias(20))
        movs = finance.conta_corrente([f.id])
        assert movs[0]["futuro"] is True and movs[0]["saldo"] is None
        # o saldo mais recente coincide com o estado "em dia"
        assert movs[1]["saldo"] == 0 == saldo_de(f).divida

    def test_so_inclui_fracoes_pedidas(self, app):
        a, b = make_fracao("A"), make_fracao("B")
        quota(a, 1, dias(-1))
        quota(b, 2, dias(-1))
        assert {m["fracao"] for m in finance.conta_corrente([a.id])} == {"A"}


class TestEmissaoQuotas:
    def test_mensal_com_fundo_de_reserva(self, app):
        configurar(orcamento_cents=120_000, fr_pct=10, dia=8)  # 100 €/mês
        a = make_fracao("A", 600)
        b = make_fracao("B", 400)
        n = finance.emitir_quotas_mensais("2026-05")
        assert n == 4
        por = {(q.fracao_id, q.tipo): q for q in Quota.query.all()}
        assert por[(a.id, "ordinaria")].valor_cents == 6_000
        assert por[(b.id, "ordinaria")].valor_cents == 4_000
        assert por[(a.id, "fundo_reserva")].valor_cents == 600
        assert por[(b.id, "fundo_reserva")].valor_cents == 400
        assert all(q.vencimento == date(2026, 5, 8) for q in por.values())

    def test_idempotente(self, app):
        configurar()
        make_fracao("A", 1000)
        assert finance.emitir_quotas_mensais("2026-05") == 2
        assert finance.emitir_quotas_mensais("2026-05") == 0
        assert Quota.query.count() == 2

    def test_fracao_nova_recebe_quota_em_falta(self, app):
        configurar()
        make_fracao("A", 500)
        finance.emitir_quotas_mensais("2026-05")
        make_fracao("B", 500)
        assert finance.emitir_quotas_mensais("2026-05") == 2

    def test_sem_orcamento_nao_emite(self, app):
        configurar(orcamento_cents=0)
        make_fracao()
        assert finance.emitir_quotas_mensais("2026-05") == 0

    def test_fundo_reserva_zero(self, app):
        configurar(fr_pct=0)
        make_fracao("A", 1000)
        finance.emitir_quotas_mensais("2026-05")
        assert {q.tipo for q in Quota.query.all()} == {"ordinaria"}

    def test_extra_repartida_por_permilagem(self, app):
        a = make_fracao("A", 250)
        b = make_fracao("B", 750)
        n = finance.emitir_quota_extra("Obras", 100_001, date(2026, 6, 30))
        assert n == 2
        valores = {q.fracao_id: q.valor_cents for q in Quota.query.filter_by(tipo="extra")}
        assert sum(valores.values()) == 100_001
        assert valores[a.id] == 25_000 and valores[b.id] == 75_001
        assert finance.emitir_quota_extra("Obras", 100_001, date(2026, 6, 30)) == 0


class TestIndicadores:
    def test_taxa_cobranca(self, app):
        ano = date.today().year
        a, b = make_fracao("A"), make_fracao("B")
        inicio = date(ano, 1, 1)
        quota(a, 1_000, inicio)
        quota(b, 1_000, inicio)
        pagamento(a, 1_000, inicio)
        assert finance.taxa_cobranca(ano) == 50

    def test_taxa_nao_passa_100_com_dividas_antigas(self, app):
        ano = date.today().year
        f = make_fracao()
        quota(f, 1_000, date(ano - 1, 6, 1))
        quota(f, 1_000, date(ano, 1, 1))
        pagamento(f, 2_000, date(ano, 1, 2))  # paga o ano anterior e o atual
        assert finance.taxa_cobranca(ano) == 100

    def test_taxa_sem_quotas(self, app):
        assert finance.taxa_cobranca(date.today().year) == 100

    def test_despesas_por_categoria(self, app):
        ano = date.today().year
        despesa(100, date(ano, 1, 5), categoria="Água")
        despesa(300, date(ano, 1, 6), categoria="Limpeza")
        despesa(200, date(ano, 1, 7), categoria="Água")
        despesa(999, date(ano - 1, 1, 7), categoria="Obras")
        assert finance.despesas_por_categoria(ano) == [("Limpeza", 300), ("Água", 300)] or \
            finance.despesas_por_categoria(ano) == [("Água", 300), ("Limpeza", 300)]

    def test_serie_mensal(self, app):
        f = make_fracao()
        pagamento(f, 12_345)
        despesa(1_000)
        s = finance.serie_mensal(12)
        assert len(s["labels"]) == len(s["receitas"]) == len(s["despesas"]) == len(s["saldo"]) == 12
        assert s["receitas"][-1] == 123.45 and s["despesas"][-1] == 10.0
        assert s["saldo"][-1] == pytest.approx(113.45)

    def test_totais_ano(self, app):
        ano = date.today().year
        configurar()
        f = make_fracao("A", 1000)
        quota(f, 500, date(ano, 1, 1), tipo="fundo_reserva")
        quota(f, 400, date(ano - 1, 1, 1), tipo="fundo_reserva")
        t = finance.totais_ano(ano)
        assert t["fundo_reserva"] == 500  # só o do próprio ano
        assert t["emitido"] == 500


def test_fracao_query_ordenada(app):
    make_fracao("B")
    make_fracao("A")
    assert [s.fracao.codigo for s in finance.saldos_fracoes()] == ["A", "B"]
    assert Fracao.query.count() == 2
