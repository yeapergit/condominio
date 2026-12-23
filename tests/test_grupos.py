"""Garagem: grupos de repartição, contadores próprios (carro elétrico), previsão e fecho anual."""
from datetime import date
from decimal import Decimal

import pytest

from condominio import finance, grupos
from condominio.models import ConsumoContador, Contador, Despesa, FechoGrupo, Grupo, Quota, db

from .conftest import login, make_fracao, make_user

ANO = date.today().year


@pytest.fixture()
def garagem(app):
    """Piso -2 do condomínio: 4 frações, quadro de carro elétrico na fração E."""
    c = make_fracao("C", 100)
    d = make_fracao("D", 100)
    e = make_fracao("E", 100)
    f = make_fracao("F", 200)
    make_fracao("Z", 500)  # não usa a garagem
    g = Grupo(nome="Garagem -2", fracoes=[c, d, e, f])
    db.session.add(g)
    db.session.commit()
    ve = Contador(nome="Quadro carro elétrico", grupo_id=g.id, fracao_id=e.id)
    db.session.add(ve)
    db.session.commit()
    return {"g": g, "ve": ve, "C": c, "D": d, "E": e, "F": f}


def fatura(g, valor, data=None, kwh_total=None, consumos=()):
    d = Despesa(data=data or date(ANO, 1, 20), categoria="Eletricidade", descricao="Eletricidade garagem",
                valor_cents=valor, pago=True, grupo=g,
                kwh_total=Decimal(kwh_total) if kwh_total is not None else None,
                consumos=[ConsumoContador(contador=c, kwh=Decimal(k) if k is not None else None, valor_cents=v)
                          for c, k, v in consumos])
    db.session.add(d)
    db.session.commit()
    return d


class TestReparticao:
    def test_sem_contador_divide_por_permilagem(self, garagem):
        g = garagem["g"]
        rep = grupos.repartir_despesa(fatura(g, 10_000))
        assert rep.por_fracao == {garagem["C"].id: 2_000, garagem["D"].id: 2_000,
                                  garagem["E"].id: 2_000, garagem["F"].id: 4_000}

    def test_contador_em_euros_descontado_e_cobrado_ao_dono(self, garagem):
        g, ve = garagem["g"], garagem["ve"]
        rep = grupos.repartir_despesa(fatura(g, 10_000, consumos=[(ve, None, 3_000)]))
        assert rep.contadores == {garagem["E"].id: 3_000}
        assert rep.restante == 7_000
        # E paga o contador + a sua parte do resto (1/5 de 70 €)
        assert rep.por_fracao[garagem["E"].id] == 3_000 + 1_400
        assert rep.por_fracao[garagem["F"].id] == 2_800
        assert sum(rep.por_fracao.values()) == 10_000

    def test_contador_em_kwh_usa_preco_medio(self, garagem):
        g, ve = garagem["g"], garagem["ve"]
        # 300 € por 1500 kWh = 0,20 €/kWh; contador gastou 400 kWh = 80 €
        rep = grupos.repartir_despesa(fatura(g, 30_000, kwh_total="1500", consumos=[(ve, "400", None)]))
        assert rep.preco_kwh == Decimal(20)
        assert rep.contadores[garagem["E"].id] == 8_000
        assert rep.restante == 22_000
        assert sum(rep.por_fracao.values()) == 30_000

    def test_kwh_com_arredondamento(self, garagem):
        g, ve = garagem["g"], garagem["ve"]
        rep = grupos.repartir_despesa(fatura(g, 10_001, kwh_total="333.333", consumos=[(ve, "111.111", None)]))
        assert sum(rep.por_fracao.values()) == 10_001

    def test_kwh_sem_total_da_fatura_da_erro(self, garagem):
        with pytest.raises(ValueError, match="kWh totais"):
            grupos.repartir_despesa(fatura(garagem["g"], 10_000, consumos=[(garagem["ve"], "100", None)]))

    def test_contador_maior_que_fatura_da_erro(self, garagem):
        with pytest.raises(ValueError, match="maior"):
            grupos.repartir_despesa(fatura(garagem["g"], 1_000, consumos=[(garagem["ve"], None, 2_000)]))

    def test_euros_tem_prioridade_sobre_kwh(self, garagem):
        rep = grupos.repartir_despesa(fatura(garagem["g"], 10_000, kwh_total="1000",
                                             consumos=[(garagem["ve"], "500", 1_234)]))
        assert rep.contadores[garagem["E"].id] == 1_234

    def test_despesa_sem_grupo(self, app):
        d = Despesa(data=date.today(), categoria="Limpeza", descricao="x", valor_cents=100)
        with pytest.raises(ValueError):
            grupos.repartir_despesa(d)

    def test_fracao_fora_do_grupo_nao_paga(self, garagem):
        rep = grupos.repartir_despesa(fatura(garagem["g"], 10_000))
        assert all(fid in {garagem[k].id for k in "CDEF"} for fid in rep.por_fracao)

    def test_despesa_de_grupo_sai_da_caixa(self, garagem):
        antes = finance.saldo_caixa()
        fatura(garagem["g"], 5_000, data=date.today())
        assert finance.saldo_caixa() == antes - 5_000


class TestPrevisao:
    def test_acumulado_e_projecao(self, garagem):
        g = garagem["g"]
        fatura(g, 10_000, data=date(ANO, 1, 20))
        fatura(g, 20_000, data=date(ANO, 2, 20))
        p = grupos.previsao(g, ANO)
        assert p.meses == 2 and p.total == 30_000
        linha_f = next(linha for linha in p.linhas if linha.fracao.codigo == "F")
        assert linha_f.acumulado == 12_000
        assert linha_f.projecao == 72_000  # média de 6 000/mês × 12

    def test_contadores_na_previsao(self, garagem):
        g, ve = garagem["g"], garagem["ve"]
        fatura(g, 10_000, consumos=[(ve, None, 2_500)])
        linha_e = next(linha for linha in grupos.previsao(g, ANO).linhas if linha.fracao.codigo == "E")
        assert linha_e.contadores == 2_500

    def test_sem_faturas(self, garagem):
        p = grupos.previsao(garagem["g"], ANO)
        assert p.meses == 0 and p.total == 0 and all(linha.projecao == 0 for linha in p.linhas)

    def test_so_conta_o_ano_pedido(self, garagem):
        fatura(garagem["g"], 10_000, data=date(ANO - 1, 12, 20))
        assert grupos.previsao(garagem["g"], ANO).total == 0

    def test_duas_faturas_no_mesmo_mes_contam_um_mes(self, garagem):
        fatura(garagem["g"], 1_000, data=date(ANO, 3, 1))
        fatura(garagem["g"], 1_000, data=date(ANO, 3, 25))
        assert grupos.previsao(garagem["g"], ANO).meses == 1

    def test_previsoes_da_fracao(self, garagem):
        fatura(garagem["g"], 10_000)
        out = grupos.previsoes_da_fracao([garagem["F"].id], ANO)
        assert len(out) == 1 and out[0][1].acumulado == 4_000
        assert grupos.previsoes_da_fracao([999], ANO) == []


class TestFechoAnual:
    def test_fecho_gera_quotas_de_acerto(self, garagem):
        g, ve = garagem["g"], garagem["ve"]
        fatura(g, 10_000, data=date(ANO, 1, 20), consumos=[(ve, None, 3_000)])
        fatura(g, 5_000, data=date(ANO, 2, 20))
        fecho = grupos.fechar_ano(g, ANO, date(ANO, 12, 31))
        quotas = {q.fracao_id: q for q in Quota.query.filter_by(tipo="rateio")}
        assert len(quotas) == 4 and len(fecho.quotas) == 4
        assert sum(q.valor_cents for q in quotas.values()) == 15_000
        assert quotas[garagem["E"].id].valor_cents == 3_000 + 1_400 + 1_000
        assert "contador próprio" in quotas[garagem["E"].id].descricao
        assert all(q.vencimento == date(ANO, 12, 31) for q in quotas.values())

    def test_acerto_entra_na_divida_da_fracao(self, garagem):
        fatura(garagem["g"], 10_000)
        grupos.fechar_ano(garagem["g"], ANO, date(ANO, 1, 1))
        divida_f = next(s for s in finance.saldos_fracoes() if s.fracao.id == garagem["F"].id).divida
        assert divida_f == 4_000

    def test_nao_fecha_duas_vezes(self, garagem):
        fatura(garagem["g"], 10_000)
        grupos.fechar_ano(garagem["g"], ANO, date(ANO, 12, 31))
        with pytest.raises(ValueError, match="já está fechado"):
            grupos.fechar_ano(garagem["g"], ANO, date(ANO, 12, 31))

    def test_nao_fecha_sem_despesas(self, garagem):
        with pytest.raises(ValueError, match="Não há despesas"):
            grupos.fechar_ano(garagem["g"], ANO, date(ANO, 12, 31))

    def test_previsao_apos_fecho_usa_valor_real(self, garagem):
        fatura(garagem["g"], 10_000, data=date(ANO, 1, 20))
        grupos.fechar_ano(garagem["g"], ANO, date(ANO, 12, 31))
        p = grupos.previsao(garagem["g"], ANO)
        assert p.fecho is not None and p.projecao_total == 10_000

    def test_anular_fecho(self, garagem):
        fatura(garagem["g"], 10_000)
        fecho = grupos.fechar_ano(garagem["g"], ANO, date(ANO, 12, 31))
        grupos.anular_fecho(fecho)
        assert Quota.query.filter_by(tipo="rateio").count() == 0 and FechoGrupo.query.count() == 0


@pytest.fixture()
def admin(app):
    make_user("adm@exemplo.pt", admin=True)
    c = app.test_client()
    login(c, "adm@exemplo.pt")
    return c


class TestPaginasAdmin:
    base = {"categoria": "Eletricidade", "descricao": "Fatura garagem", "data": f"{ANO}-03-20", "pago": "1"}

    def test_criar_grupo(self, admin):
        a, b = make_fracao("A"), make_fracao("B")
        admin.post("/admin/grupos/novo", data={"nome": "Garagem -1", "fracoes": [a.id, b.id]})
        g = Grupo.query.one()
        assert g.nome == "Garagem -1" and {f.codigo for f in g.fracoes} == {"A", "B"}

    def test_grupo_sem_fracoes_recusado(self, admin):
        admin.post("/admin/grupos/novo", data={"nome": "Vazio"})
        assert Grupo.query.count() == 0

    def test_nome_duplicado(self, admin, garagem):
        r = admin.post("/admin/grupos/novo", data={"nome": "Garagem -2", "fracoes": [garagem["C"].id]},
                       follow_redirects=True)
        assert "Já existe" in r.get_data(as_text=True)

    def test_editar_membros(self, admin, garagem):
        g = garagem["g"]
        admin.post(f"/admin/grupos/{g.id}", data={"nome": "Garagem -2", "fracoes": [garagem["C"].id, garagem["D"].id]})
        assert {f.codigo for f in g.fracoes} == {"C", "D"}

    def test_contador_tem_de_ser_de_fracao_do_grupo(self, admin, garagem):
        fora = make_fracao("Y", 10)
        admin.post(f"/admin/grupos/{garagem['g'].id}/contadores", data={"nome": "VE", "fracao_id": fora.id})
        assert Contador.query.count() == 1
        admin.post(f"/admin/grupos/{garagem['g'].id}/contadores", data={"nome": "VE 2", "fracao_id": garagem["C"].id})
        assert Contador.query.count() == 2

    def test_despesa_de_grupo_com_contador_em_kwh(self, admin, garagem):
        g, ve = garagem["g"], garagem["ve"]
        admin.post("/admin/despesas/nova", data={**self.base, "valor": "300,00", "grupo_id": g.id,
                                                 "kwh_total": "1.500", f"consumo_kwh_{ve.id}": "400"})
        d = Despesa.query.one()
        assert d.grupo_id == g.id and d.kwh_total == Decimal("1500")
        assert d.consumos[0].kwh == Decimal("400") and d.consumos[0].valor_cents is None
        assert grupos.repartir_despesa(d).contadores[garagem["E"].id] == 8_000

    def test_despesa_de_grupo_com_contador_em_euros(self, admin, garagem):
        g, ve = garagem["g"], garagem["ve"]
        admin.post("/admin/despesas/nova", data={**self.base, "valor": "100", "grupo_id": g.id,
                                                 f"consumo_eur_{ve.id}": "25,50"})
        assert Despesa.query.one().consumos[0].valor_cents == 2_550

    def test_despesa_de_grupo_invalida_nao_grava(self, admin, garagem):
        g, ve = garagem["g"], garagem["ve"]
        r = admin.post("/admin/despesas/nova", data={**self.base, "valor": "100", "grupo_id": g.id,
                                                     f"consumo_kwh_{ve.id}": "50"}, follow_redirects=True)
        assert "kWh totais" in r.get_data(as_text=True) and Despesa.query.count() == 0
        admin.post("/admin/despesas/nova", data={**self.base, "valor": "10", "grupo_id": g.id,
                                                 f"consumo_eur_{ve.id}": "50"})
        admin.post("/admin/despesas/nova", data={**self.base, "valor": "10", "grupo_id": "999"})
        admin.post("/admin/despesas/nova", data={**self.base, "valor": "10", "grupo_id": g.id, "kwh_total": "abc"})
        assert Despesa.query.count() == 0

    def test_editar_despesa_para_predio_remove_consumos(self, admin, garagem):
        g, ve = garagem["g"], garagem["ve"]
        d = fatura(g, 10_000, data=date(ANO, 3, 20), consumos=[(ve, None, 1_000)])
        admin.post(f"/admin/despesas/{d.id}", data={**self.base, "valor": "100", "grupo_id": ""})
        assert d.grupo_id is None and d.consumos == []

    def test_fechar_e_bloquear_alteracoes(self, admin, garagem):
        g = garagem["g"]
        d = fatura(g, 10_000, data=date(ANO, 3, 20))
        admin.post(f"/admin/grupos/{g.id}/fechar", data={"ano": ANO, "vencimento": f"{ANO}-12-31"})
        assert FechoGrupo.query.count() == 1 and Quota.query.filter_by(tipo="rateio").count() == 4
        admin.post(f"/admin/despesas/{d.id}", data={**self.base, "valor": "999", "grupo_id": g.id})
        admin.post(f"/admin/despesas/{d.id}/apagar")
        assert d.valor_cents == 10_000 and Despesa.query.count() == 1
        # nova despesa nesse ano/grupo também é recusada
        admin.post("/admin/despesas/nova", data={**self.base, "valor": "5", "grupo_id": g.id})
        assert Despesa.query.count() == 1

    def test_anular_fecho_pela_pagina(self, admin, garagem):
        fatura(garagem["g"], 10_000)
        fecho = grupos.fechar_ano(garagem["g"], ANO, date(ANO, 12, 31))
        admin.post(f"/admin/fechos/{fecho.id}/anular")
        assert FechoGrupo.query.count() == 0

    def test_nao_apaga_grupo_com_despesas(self, admin, garagem):
        fatura(garagem["g"], 1_000)
        admin.post(f"/admin/grupos/{garagem['g'].id}/apagar")
        assert Grupo.query.count() == 1

    def test_nao_apaga_contador_com_leituras(self, admin, garagem):
        fatura(garagem["g"], 1_000, consumos=[(garagem["ve"], None, 100)])
        admin.post(f"/admin/contadores/{garagem['ve'].id}/apagar")
        assert Contador.query.count() == 1

    def test_paginas_renderizam(self, admin, garagem):
        fatura(garagem["g"], 10_000, consumos=[(garagem["ve"], None, 1_000)])
        for url in ["/admin/grupos", f"/admin/grupos?ano={ANO}", "/admin/despesas", "/admin/",
                    f"/admin/fracoes/{garagem['E'].id}"]:
            r = admin.get(url)
            assert r.status_code == 200, url
        assert "Garagem -2" in admin.get("/admin/grupos").get_data(as_text=True)


def test_condomino_ve_previsao_da_garagem(garagem):
    from flask import current_app
    u = make_user("eva@exemplo.pt", "Eva Rocha")
    garagem["E"].proprietario_id = u.id
    db.session.commit()
    fatura(garagem["g"], 10_000, consumos=[(garagem["ve"], None, 2_000)])
    c = current_app.test_client()
    login(c, "eva@exemplo.pt")
    html = c.get("/minha/").get_data(as_text=True)
    assert "Garagem -2" in html and "contador próprio" in html


def test_condomino_nao_acede_a_grupos(garagem):
    from flask import current_app
    make_user("ana@exemplo.pt")
    c = current_app.test_client()
    login(c, "ana@exemplo.pt")
    assert c.get("/admin/grupos").status_code == 403
    assert c.post(f"/admin/grupos/{garagem['g'].id}/fechar", data={"ano": ANO}).status_code == 403
