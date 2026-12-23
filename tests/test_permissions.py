"""Quem pode ver e fazer o quê."""
import pytest

from condominio.models import Fracao

from .conftest import login

ADMIN_GET = ["/admin/", "/admin/fracoes", "/admin/quotas", "/admin/pagamentos", "/admin/despesas",
             "/admin/condominos", "/admin/avisos", "/admin/ocorrencias", "/admin/configuracao",
             "/admin/exportar/devedores.csv", "/admin/exportar/despesas.csv", "/admin/fracoes/1"]
ADMIN_POST = ["/admin/fracoes/nova", "/admin/fracoes/1", "/admin/fracoes/1/apagar", "/admin/condominos/novo",
              "/admin/condominos/1", "/admin/quotas/emitir", "/admin/quotas/extra", "/admin/quotas/1/apagar",
              "/admin/pagamentos/novo", "/admin/pagamentos/1/apagar", "/admin/despesas/nova",
              "/admin/despesas/1", "/admin/despesas/1/apagar", "/admin/avisos", "/admin/avisos/1/apagar",
              "/admin/ocorrencias/1", "/admin/configuracao"]
RESIDENT_GET = ["/minha/", "/minha/conta", "/minha/despesas", "/minha/avisos", "/minha/ocorrencias", "/perfil"]


@pytest.mark.parametrize("url", ADMIN_GET + RESIDENT_GET)
def test_anonimo_vai_para_login(demo_app, url):
    r = demo_app.test_client().get(url)
    assert r.status_code == 302 and "/login" in r.headers["Location"]


@pytest.mark.parametrize("url", ADMIN_POST)
def test_anonimo_nao_altera_nada(demo_app, url):
    r = demo_app.test_client().post(url, data={})
    assert r.status_code == 302 and "/login" in r.headers["Location"]


@pytest.mark.parametrize("url", ADMIN_GET)
def test_condomino_nao_ve_admin(demo_app, url):
    c = demo_app.test_client()
    login(c, "ana@exemplo.pt")
    assert c.get(url).status_code == 403


@pytest.mark.parametrize("url", ADMIN_POST)
def test_condomino_nao_altera_admin(demo_app, url):
    c = demo_app.test_client()
    login(c, "ana@exemplo.pt")
    assert c.post(url, data={"valor": "1", "fracao_id": "1", "metodo": "mbway", "nome": "x"}).status_code == 403


def test_condomino_so_ve_as_suas_fracoes(demo_app):
    c = demo_app.test_client()
    login(c, "ana@exemplo.pt")
    for url in ("/minha/", "/minha/conta"):
        html = c.get(url).get_data(as_text=True)
        assert "R/C Esq." in html          # fração A, da Ana
        assert "4.º Dto." not in html      # fração J, de outra pessoa
        assert "João Almeida" not in html  # nome de outro condómino


def test_condomino_nao_ve_lista_de_devedores(demo_app):
    c = demo_app.test_client()
    login(c, "ana@exemplo.pt")
    html = c.get("/minha/").get_data(as_text=True)
    assert "Quem deve" not in html


def test_condomino_sem_fracao(demo_app):
    from .conftest import make_user
    make_user("sem@exemplo.pt", "Sem Fração")
    c = demo_app.test_client()
    login(c, "sem@exemplo.pt")
    assert "Ainda não tem frações" in c.get("/minha/").get_data(as_text=True)
    assert c.get("/minha/conta").status_code == 200


def test_admin_ve_tudo(demo_app):
    c = demo_app.test_client()
    login(c, "admin@exemplo.pt")
    fid = Fracao.query.first().id
    for url in ADMIN_GET[:-1] + [f"/admin/fracoes/{fid}"]:
        assert c.get(url).status_code == 200, url
