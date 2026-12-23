"""Fluxos do painel de administração."""
import base64
import zlib
from datetime import date

import pytest

from condominio import finance
from condominio.models import (Aviso, Condominio, Despesa, Fracao, Ocorrencia, Pagamento, Quota,
                               User, db)

from .conftest import configurar, login, make_fracao, make_user


@pytest.fixture()
def admin(app):
    u = make_user("adm@exemplo.pt", "Admin", admin=True)
    c = app.test_client()
    login(c, "adm@exemplo.pt")
    c.user = u
    return c


def flashes(r):
    return r.get_data(as_text=True)


class TestFracoes:
    def test_criar(self, admin):
        dono = make_user("dono@exemplo.pt")
        admin.post("/admin/fracoes/nova", data={"codigo": "A", "designacao": "1.º Esq.", "permilagem": "250",
                                                "tipo": "Habitação", "proprietario_id": dono.id})
        f = Fracao.query.one()
        assert (f.codigo, f.permilagem, f.proprietario_id) == ("A", 250, dono.id)

    def test_codigo_duplicado(self, admin):
        make_fracao("A")
        r = admin.post("/admin/fracoes/nova", data={"codigo": "A", "designacao": "x", "permilagem": "10"},
                       follow_redirects=True)
        assert "Já existe" in flashes(r) and Fracao.query.count() == 1

    @pytest.mark.parametrize("perm", ["0", "1001", "abc", ""])
    def test_permilagem_invalida(self, admin, perm):
        admin.post("/admin/fracoes/nova", data={"codigo": "A", "designacao": "x", "permilagem": perm})
        assert Fracao.query.count() == 0

    def test_condomino_inexistente(self, admin):
        r = admin.post("/admin/fracoes/nova", data={"codigo": "A", "designacao": "x", "permilagem": "10",
                                                    "proprietario_id": "9999"}, follow_redirects=True)
        assert "Condómino inválido" in flashes(r) and Fracao.query.count() == 0

    def test_editar_e_desassociar(self, admin):
        dono = make_user("dono@exemplo.pt")
        f = make_fracao("A", dono=dono)
        admin.post(f"/admin/fracoes/{f.id}", data={"codigo": "A1", "designacao": "R/C", "permilagem": "300",
                                                   "proprietario_id": ""})
        assert (f.codigo, f.permilagem, f.proprietario_id) == ("A1", 300, None)

    def test_pode_associar_a_admin(self, admin):
        f = make_fracao("A")
        admin.post(f"/admin/fracoes/{f.id}", data={"codigo": "A", "designacao": "x", "permilagem": "10",
                                                   "proprietario_id": admin.user.id})
        assert f.proprietario_id == admin.user.id

    def test_apagar_sem_movimentos(self, admin):
        f = make_fracao("A")
        admin.post(f"/admin/fracoes/{f.id}/apagar")
        assert Fracao.query.count() == 0

    def test_nao_apaga_com_movimentos(self, admin):
        f = make_fracao("A")
        db.session.add(Pagamento(fracao_id=f.id, valor_cents=100, metodo="mbway"))
        db.session.commit()
        admin.post(f"/admin/fracoes/{f.id}/apagar")
        assert Fracao.query.count() == 1

    def test_404(self, admin):
        assert admin.get("/admin/fracoes/999").status_code == 404


class TestCondominos:
    def test_criar_com_password(self, admin):
        admin.post("/admin/condominos/novo", data={"nome": "Novo", "email": "Novo@Exemplo.pt", "password": "segura123"})
        u = User.query.filter_by(email="novo@exemplo.pt").one()
        assert not u.is_admin and u.check_password("segura123")

    def test_password_gerada_mostrada_mas_nao_no_cookie(self, admin):
        r = admin.post("/admin/condominos/novo", data={"nome": "Novo", "email": "novo@exemplo.pt"})
        assert r.status_code == 200 and "Palavra-passe temporária" in r.get_data(as_text=True)
        for header in r.headers.getlist("Set-Cookie"):
            if header.startswith("session="):
                valor = header.split(";")[0][len("session="):]
                comprimido = valor.startswith(".")
                payload = valor.lstrip(".").split(".")[0]
                raw = base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))
                texto = (zlib.decompress(raw) if comprimido else raw).decode("utf-8", "replace")
                assert "tempor" not in texto

    def test_email_invalido_e_duplicado(self, admin):
        admin.post("/admin/condominos/novo", data={"nome": "X", "email": "sem-arroba"})
        r = admin.post("/admin/condominos/novo", data={"nome": "X", "email": "adm@exemplo.pt", "password": "segura123"},
                       follow_redirects=True)
        assert "Já existe" in r.get_data(as_text=True)
        assert User.query.count() == 1

    def test_password_curta(self, admin):
        admin.post("/admin/condominos/novo", data={"nome": "X", "email": "x@exemplo.pt", "password": "123"})
        assert User.query.filter_by(email="x@exemplo.pt").count() == 0

    def test_editar_promover_desativar(self, admin):
        u = make_user("ana@exemplo.pt")
        admin.post(f"/admin/condominos/{u.id}", data={"nome": "Ana S.", "email": "ana@exemplo.pt", "role": "admin"})
        assert u.nome == "Ana S." and u.is_admin and not u.ativo  # checkbox "ativo" não enviada

    def test_admin_nao_se_despromove(self, admin):
        admin.post(f"/admin/condominos/{admin.user.id}", data={"nome": "Admin", "email": "adm@exemplo.pt",
                                                                "role": "condomino"})
        assert admin.user.is_admin and admin.user.ativo

    def test_reset_password(self, admin):
        u = make_user("ana@exemplo.pt")
        admin.post(f"/admin/condominos/{u.id}", data={"nome": "Ana", "email": "ana@exemplo.pt",
                                                      "ativo": "1", "password": "reposta-123"})
        assert u.check_password("reposta-123")


class TestQuotas:
    def test_emitir_mes(self, admin):
        configurar()
        make_fracao("A", 1000)
        admin.post("/admin/quotas/emitir", data={"periodo": "2026-07"})
        assert Quota.query.filter_by(periodo="2026-07").count() == 2

    def test_emitir_sem_orcamento_redireciona(self, admin):
        configurar(orcamento_cents=0)
        make_fracao("A", 1000)
        r = admin.post("/admin/quotas/emitir", data={"periodo": "2026-07"})
        assert "/admin/configuracao" in r.headers["Location"] and Quota.query.count() == 0

    @pytest.mark.parametrize("periodo", ["", "2026-7", "julho", "2026-07-01"])
    def test_periodo_invalido(self, admin, periodo):
        configurar()
        make_fracao("A", 1000)
        admin.post("/admin/quotas/emitir", data={"periodo": periodo})
        assert Quota.query.count() == 0

    def test_extra(self, admin):
        make_fracao("A", 500)
        make_fracao("B", 500)
        admin.post("/admin/quotas/extra", data={"descricao": "Elevador", "valor": "1.000,01", "vencimento": "2026-08-01"})
        assert sum(q.valor_cents for q in Quota.query.filter_by(tipo="extra")) == 100_001

    def test_anular(self, admin):
        configurar()
        make_fracao("A", 1000)
        finance.emitir_quotas_mensais("2026-07")
        q = Quota.query.first()
        admin.post(f"/admin/quotas/{q.id}/apagar")
        assert Quota.query.count() == 1

    def test_lista_com_periodo_invalido_usa_mes_atual(self, admin):
        assert admin.get("/admin/quotas?periodo=lixo").status_code == 200


class TestPagamentos:
    def test_registar(self, admin):
        f = make_fracao("A")
        admin.post("/admin/pagamentos/novo", data={"fracao_id": f.id, "valor": "50,00", "metodo": "mbway",
                                                   "data": "2026-12-01", "referencia": "R1"})
        p = Pagamento.query.one()
        assert (p.valor_cents, p.metodo, p.data, p.referencia) == (5_000, "mbway", date(2026, 12, 1), "R1")

    @pytest.mark.parametrize("dados", [
        {"fracao_id": "", "valor": "10", "metodo": "mbway"},
        {"fracao_id": "abc", "valor": "10", "metodo": "mbway"},
        {"fracao_id": "999", "valor": "10", "metodo": "mbway"},
        {"fracao_id": "1", "valor": "-10", "metodo": "mbway"},
        {"fracao_id": "1", "valor": "10", "metodo": "bitcoin"},
        {"fracao_id": "1", "valor": "10", "metodo": "mbway", "data": "31-12-2026"},
    ])
    def test_invalido_nao_grava_nem_rebenta(self, admin, dados):
        make_fracao("A")
        r = admin.post("/admin/pagamentos/novo", data={**dados, "voltar": "fracao"})
        assert r.status_code == 302 and Pagamento.query.count() == 0

    def test_voltar_para_fracao(self, admin):
        f = make_fracao("A")
        r = admin.post("/admin/pagamentos/novo", data={"fracao_id": f.id, "valor": "1", "metodo": "mbway", "voltar": "fracao"})
        assert r.headers["Location"].endswith(f"/admin/fracoes/{f.id}")

    def test_apagar(self, admin):
        f = make_fracao("A")
        db.session.add(Pagamento(fracao_id=f.id, valor_cents=100, metodo="mbway"))
        db.session.commit()
        admin.post(f"/admin/pagamentos/{Pagamento.query.one().id}/apagar")
        assert Pagamento.query.count() == 0


class TestDespesas:
    base = {"categoria": "Limpeza", "descricao": "Limpeza mensal", "valor": "120,50", "data": "2026-11-10"}

    def test_registar_paga_sem_data_de_pagamento(self, admin):
        admin.post("/admin/despesas/nova", data={**self.base, "pago": "1"})
        d = Despesa.query.one()
        assert d.valor_cents == 12_050 and d.pago and d.data_pagamento == date(2026, 11, 10)

    def test_registar_com_data_de_pagamento(self, admin):
        admin.post("/admin/despesas/nova", data={**self.base, "pago": "1", "data_pagamento": "2026-12-05"})
        assert Despesa.query.one().data_caixa == date(2026, 12, 5)

    def test_data_de_pagamento_anterior_recusada(self, admin):
        admin.post("/admin/despesas/nova", data={**self.base, "pago": "1", "data_pagamento": "2026-11-01"})
        assert Despesa.query.count() == 0

    def test_por_pagar_nao_tem_data_de_pagamento(self, admin):
        admin.post("/admin/despesas/nova", data={**self.base, "data_pagamento": "2026-12-05"})
        d = Despesa.query.one()
        assert not d.pago and d.data_pagamento is None

    def test_categoria_invalida(self, admin):
        admin.post("/admin/despesas/nova", data={**self.base, "categoria": "Férias"})
        assert Despesa.query.count() == 0

    def test_editar_marcar_paga(self, admin):
        admin.post("/admin/despesas/nova", data=self.base)
        d = Despesa.query.one()
        admin.post(f"/admin/despesas/{d.id}", data={**self.base, "pago": "1", "data_pagamento": "2026-12-20"})
        assert d.pago and d.data_pagamento == date(2026, 12, 20)

    def test_apagar(self, admin):
        admin.post("/admin/despesas/nova", data=self.base)
        admin.post(f"/admin/despesas/{Despesa.query.one().id}/apagar")
        assert Despesa.query.count() == 0

    @pytest.mark.parametrize("ano", ["0", "99999", "abc", "-1"])
    def test_ano_invalido_nao_rebenta(self, admin, ano):
        assert admin.get(f"/admin/despesas?ano={ano}").status_code == 200
        assert admin.get(f"/admin/exportar/despesas.csv?ano={ano}").status_code == 200


class TestConfiguracao:
    base = {"nome": "Edifício", "orcamento": "21.600,00", "saldo_inicial": "0,00",
            "fundo_reserva_pct": "10", "dia_vencimento": "8"}

    def test_grava_com_saldo_zero(self, admin):
        r = admin.post("/admin/configuracao", data=self.base, follow_redirects=True)
        assert "Configuração guardada" in r.get_data(as_text=True)
        c = Condominio.get()
        assert c.orcamento_anual_cents == 2_160_000 and c.saldo_inicial_cents == 0

    def test_saldo_negativo_e_orcamento_zero(self, admin):
        admin.post("/admin/configuracao", data={**self.base, "saldo_inicial": "-150,00", "orcamento": "0"})
        c = Condominio.get()
        assert c.saldo_inicial_cents == -15_000 and c.orcamento_anual_cents == 0

    def test_formulario_reenviado_tal_como_mostrado(self, admin):
        """O que o formulário mostra tem de voltar a ser aceite (bug do review)."""
        admin.post("/admin/configuracao", data=self.base)
        admin.get("/admin/configuracao")
        r = admin.post("/admin/configuracao", data=self.base, follow_redirects=True)
        assert "Configuração guardada" in r.get_data(as_text=True)

    @pytest.mark.parametrize("campo,valor", [("dia_vencimento", "31"), ("fundo_reserva_pct", "101"), ("nome", "")])
    def test_validacoes(self, admin, campo, valor):
        admin.post("/admin/configuracao", data={**self.base, campo: valor})
        assert Condominio.get().orcamento_anual_cents == 0


class TestAvisosEOcorrencias:
    def test_publicar_e_apagar_aviso(self, admin):
        admin.post("/admin/avisos", data={"titulo": "Assembleia", "corpo": "Dia 10", "fixado": "1"})
        a = Aviso.query.one()
        assert a.fixado and a.autor_id == admin.user.id
        admin.post(f"/admin/avisos/{a.id}/apagar")
        assert Aviso.query.count() == 0

    def test_aviso_vazio(self, admin):
        admin.post("/admin/avisos", data={"titulo": "", "corpo": ""})
        assert Aviso.query.count() == 0

    def test_responder_ocorrencia(self, admin):
        u = make_user("ana@exemplo.pt")
        o = Ocorrencia(titulo="Luz", descricao="Fundida", autor_id=u.id)
        db.session.add(o)
        db.session.commit()
        admin.post(f"/admin/ocorrencias/{o.id}", data={"estado": "resolvida", "resposta": "Trocada"})
        assert (o.estado, o.resposta) == ("resolvida", "Trocada")

    def test_estado_invalido_ignorado(self, admin):
        u = make_user("ana@exemplo.pt")
        o = Ocorrencia(titulo="Luz", descricao="Fundida", autor_id=u.id)
        db.session.add(o)
        db.session.commit()
        admin.post(f"/admin/ocorrencias/{o.id}", data={"estado": "apagada"})
        assert o.estado == "aberta"


class TestExportacoes:
    def test_csv_devedores(self, admin):
        f = make_fracao("A", dono=make_user("ana@exemplo.pt", "Ana"))
        db.session.add(Quota(fracao_id=f.id, valor_cents=12_345, vencimento=date(2026, 1, 1), periodo="2026-01",
                             tipo="ordinaria", descricao="q"))
        db.session.commit()
        r = admin.get("/admin/exportar/devedores.csv")
        texto = r.get_data(as_text=True)
        assert r.mimetype == "text/csv" and "Ana" in texto and "123,45" in texto

    @pytest.mark.parametrize("perigoso", ["=HYPERLINK(\"x\")", "+1+1", "-2+3", "@SUM(A1)"])
    def test_csv_sem_injecao_de_formulas(self, admin, perigoso):
        admin.post("/admin/despesas/nova", data={"categoria": "Outros", "descricao": perigoso, "valor": "1",
                                                 "data": "2026-12-20"})
        import csv
        import io
        texto = admin.get("/admin/exportar/despesas.csv?ano=2026").get_data(as_text=True).lstrip("\ufeff")
        linhas = list(csv.reader(io.StringIO(texto), delimiter=";"))
        assert linhas[1][3] == "'" + perigoso
