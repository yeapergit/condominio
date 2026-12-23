"""Acesso por link pessoal (sem palavra-passe)."""
import re

import pytest

from condominio.models import ACESSO_LINK, User, db

from .conftest import login, make_user


@pytest.fixture()
def admin(app):
    make_user("adm@exemplo.pt", admin=True)
    c = app.test_client()
    login(c, "adm@exemplo.pt")
    return c


def token_da_pagina(html: str) -> str:
    return re.search(r"/entrar#([A-Za-z0-9_\-]+)", html).group(1)


def criar_com_link(admin, email="bruno@exemplo.pt"):
    r = admin.post("/admin/condominos/novo", data={"nome": "Bruno Costa", "email": email, "acesso": "link"})
    assert r.status_code == 200
    return r, token_da_pagina(r.get_data(as_text=True))


def entrar(client, token):
    return client.post("/entrar", data={"token": token})


class TestCriacao:
    def test_criar_mostra_link_e_qr(self, admin):
        r, token = criar_com_link(admin)
        html = r.get_data(as_text=True)
        assert "<svg" in html and "Copiar" in html and len(token) >= 40
        assert r.headers["Cache-Control"] == "no-store"
        u = User.query.filter_by(email="bruno@exemplo.pt").one()
        assert u.acesso == ACESSO_LINK and u.tem_link_ativo

    def test_token_guardado_so_como_hash(self, admin):
        _, token = criar_com_link(admin)
        u = User.query.filter_by(email="bruno@exemplo.pt").one()
        assert u.link_token_hash == User.hash_token(token) and token not in u.link_token_hash

    def test_admin_nao_pode_usar_link(self, admin):
        admin.post("/admin/condominos/novo", data={"nome": "X", "email": "x@exemplo.pt", "acesso": "link", "role": "admin"})
        assert User.query.filter_by(email="x@exemplo.pt").count() == 0

    def test_acesso_invalido(self, admin):
        admin.post("/admin/condominos/novo", data={"nome": "X", "email": "x@exemplo.pt", "acesso": "magia"})
        assert User.query.filter_by(email="x@exemplo.pt").count() == 0


class TestEntrar:
    def test_entrar_com_link(self, app, admin):
        _, token = criar_com_link(admin)
        c = app.test_client()
        r = entrar(c, token)
        assert r.status_code == 302 and r.headers["Location"] == "/"
        assert c.get("/minha/").status_code == 200

    def test_sessao_persistente(self, app, admin):
        _, token = criar_com_link(admin)
        r = entrar(app.test_client(), token)
        assert any(h.startswith("remember_token=") for h in r.headers.getlist("Set-Cookie"))

    @pytest.mark.parametrize("token", ["", "curto", "x" * 43, "a" * 500])
    def test_token_errado(self, app, admin, token):
        criar_com_link(admin)
        c = app.test_client()
        r = entrar(c, token)
        assert r.status_code == 200 and "Link inválido" in r.get_data(as_text=True)
        assert c.get("/minha/").status_code == 302

    def test_pagina_get_nao_recebe_token(self, app):
        """O token vai no fragmento (#), que o browser não envia; a página GET não depende dele."""
        r = app.test_client().get("/entrar")
        assert r.status_code == 200 and "location.hash" in r.get_data(as_text=True)

    def test_utilizador_inativo(self, app, admin):
        _, token = criar_com_link(admin)
        u = User.query.filter_by(email="bruno@exemplo.pt").one()
        u.ativo = False
        db.session.commit()
        assert entrar(app.test_client(), token).status_code == 200

    def test_password_nao_funciona_para_conta_link(self, app, admin):
        criar_com_link(admin)
        r = login(app.test_client(), "bruno@exemplo.pt", "demo1234")
        assert r.request.path == "/login"

    def test_rate_limit(self, make_app):
        app = make_app(RATELIMIT_ENABLED=True)
        c = app.test_client()
        codes = [c.post("/entrar", data={"token": "x" * 43}).status_code for _ in range(11)]
        assert codes[-1] == 429


class TestGestao:
    def test_novo_link_invalida_o_anterior_e_sessoes(self, app, admin):
        _, antigo = criar_com_link(admin)
        u = User.query.filter_by(email="bruno@exemplo.pt").one()
        telemovel = app.test_client()
        entrar(telemovel, antigo)
        r = admin.post(f"/admin/condominos/{u.id}/link")
        novo = token_da_pagina(r.get_data(as_text=True))
        assert novo != antigo
        assert telemovel.get("/minha/").status_code == 302          # sessão antiga terminou
        assert entrar(app.test_client(), antigo).status_code == 200  # link antigo recusado
        assert entrar(app.test_client(), novo).status_code == 302

    def test_revogar(self, app, admin):
        _, token = criar_com_link(admin)
        u = User.query.filter_by(email="bruno@exemplo.pt").one()
        c = app.test_client()
        entrar(c, token)
        admin.post(f"/admin/condominos/{u.id}/link/revogar")
        assert not u.tem_link_ativo
        assert c.get("/minha/").status_code == 302
        assert entrar(app.test_client(), token).status_code == 200

    def test_mudar_de_password_para_link(self, app, admin):
        u = make_user("ana@exemplo.pt", "Ana")
        r = admin.post(f"/admin/condominos/{u.id}", data={"nome": "Ana", "email": "ana@exemplo.pt", "ativo": "1",
                                                          "acesso": "link"})
        token = token_da_pagina(r.get_data(as_text=True))
        assert u.usa_link
        assert login(app.test_client(), "ana@exemplo.pt").request.path == "/login"  # palavra-passe antiga já não serve
        assert entrar(app.test_client(), token).status_code == 302

    def test_mudar_de_link_para_password_exige_password(self, app, admin):
        _, token = criar_com_link(admin)
        u = User.query.filter_by(email="bruno@exemplo.pt").one()
        dados = {"nome": "Bruno", "email": "bruno@exemplo.pt", "ativo": "1", "acesso": "password"}
        admin.post(f"/admin/condominos/{u.id}", data=dados)
        assert u.usa_link
        admin.post(f"/admin/condominos/{u.id}", data={**dados, "password": "nova-segura-1"})
        assert not u.usa_link and u.link_token_hash is None
        assert entrar(app.test_client(), token).status_code == 200
        assert login(app.test_client(), "bruno@exemplo.pt", "nova-segura-1").request.path == "/minha/"

    def test_editar_sem_mudar_acesso_mantem_link(self, admin):
        _, token = criar_com_link(admin)
        u = User.query.filter_by(email="bruno@exemplo.pt").one()
        r = admin.post(f"/admin/condominos/{u.id}", data={"nome": "Bruno C.", "email": "bruno@exemplo.pt",
                                                          "ativo": "1", "acesso": "link"})
        assert r.status_code == 302 and u.link_token_hash == User.hash_token(token)

    def test_novo_link_so_para_contas_link(self, admin):
        u = make_user("ana@exemplo.pt")
        assert admin.post(f"/admin/condominos/{u.id}/link").status_code == 400
        assert admin.post(f"/admin/condominos/{u.id}/link/revogar").status_code == 400

    def test_lista_mostra_estado(self, admin):
        criar_com_link(admin)
        html = admin.get("/admin/condominos").get_data(as_text=True)
        assert "Link ativo" in html and "Novo link" in html

    def test_condomino_nao_gera_links(self, app, admin):
        _, token = criar_com_link(admin)
        c = app.test_client()
        entrar(c, token)
        u = User.query.filter_by(email="bruno@exemplo.pt").one()
        assert c.post(f"/admin/condominos/{u.id}/link").status_code == 403


def test_perfil_de_conta_link(app, admin):
    _, token = criar_com_link(admin)
    c = app.test_client()
    entrar(c, token)
    html = c.get("/perfil").get_data(as_text=True)
    assert "link pessoal" in html and "Palavra-passe atual" not in html
    assert c.post("/perfil", data={"acao": "password", "atual": "x", "nova": "y" * 10, "confirmar": "y" * 10}).status_code == 400
    c.post("/perfil", data={"acao": "dados", "telefone": "910000000"})
    assert User.query.filter_by(email="bruno@exemplo.pt").one().telefone == "910000000"
