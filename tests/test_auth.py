"""Autenticação, sessões e proteções (CSRF, rate limit, redirecionamentos)."""
from condominio.models import db

from .conftest import PASSWORD, login, make_user


def test_login_valido_condomino(app):
    make_user("ana@exemplo.pt", "Ana Silva")
    r = login(app.test_client(), "ana@exemplo.pt")
    assert r.request.path == "/minha/"


def test_login_valido_admin(app):
    make_user("adm@exemplo.pt", admin=True)
    r = login(app.test_client(), "adm@exemplo.pt")
    assert r.request.path == "/admin/"


def test_email_ignora_maiusculas_e_espacos(app):
    make_user("ana@exemplo.pt")
    r = login(app.test_client(), "  ANA@Exemplo.PT ")
    assert r.request.path == "/minha/"


def test_password_errada(app):
    make_user("ana@exemplo.pt")
    r = login(app.test_client(), "ana@exemplo.pt", "errada")
    assert r.request.path == "/login" and "incorretos" in r.get_data(as_text=True)


def test_email_inexistente_mesma_mensagem(app):
    r = login(app.test_client(), "ninguem@exemplo.pt")
    assert "Email ou palavra-passe incorretos" in r.get_data(as_text=True)


def test_utilizador_inativo_nao_entra(app):
    make_user("ana@exemplo.pt", ativo=False)
    r = login(app.test_client(), "ana@exemplo.pt")
    assert r.request.path == "/login"


def test_desativar_termina_sessao(app):
    u = make_user("ana@exemplo.pt")
    c = app.test_client()
    login(c, "ana@exemplo.pt")
    u.ativo = False
    db.session.commit()
    assert c.get("/minha/").status_code == 302


def test_open_redirect_bloqueado(app):
    make_user("ana@exemplo.pt")
    c = app.test_client()
    for alvo in ("https://malicioso.example", "//malicioso.example", "javascript:alert(1)"):
        r = c.post(f"/login?next={alvo}", data={"email": "ana@exemplo.pt", "password": PASSWORD})
        assert "malicioso" not in r.headers["Location"] and "javascript" not in r.headers["Location"]
        c.post("/logout")


def test_next_local_respeitado(app):
    make_user("ana@exemplo.pt")
    r = app.test_client().post("/login?next=/minha/avisos", data={"email": "ana@exemplo.pt", "password": PASSWORD})
    assert r.headers["Location"] == "/minha/avisos"


def test_logout_so_por_post(app):
    make_user("ana@exemplo.pt")
    c = app.test_client()
    login(c, "ana@exemplo.pt")
    assert c.get("/logout").status_code == 405
    c.post("/logout")
    assert c.get("/minha/").status_code == 302


class TestPerfil:
    def test_mudar_password(self, app):
        u = make_user("ana@exemplo.pt")
        c = app.test_client()
        login(c, "ana@exemplo.pt")
        r = c.post("/perfil", data={"acao": "password", "atual": PASSWORD, "nova": "nova-segura-1",
                                    "confirmar": "nova-segura-1"}, follow_redirects=True)
        assert "alterada" in r.get_data(as_text=True)
        assert u.check_password("nova-segura-1")
        assert c.get("/minha/").status_code == 200  # a sessão atual continua válida

    def test_mudar_password_termina_outras_sessoes(self, app):
        make_user("ana@exemplo.pt")
        telemovel, portatil = app.test_client(), app.test_client()
        login(telemovel, "ana@exemplo.pt")
        login(portatil, "ana@exemplo.pt")
        portatil.post("/perfil", data={"acao": "password", "atual": PASSWORD, "nova": "nova-segura-1",
                                       "confirmar": "nova-segura-1"})
        assert telemovel.get("/minha/").status_code == 302
        assert portatil.get("/minha/").status_code == 200

    def test_password_atual_errada(self, app):
        u = make_user("ana@exemplo.pt")
        c = app.test_client()
        login(c, "ana@exemplo.pt")
        c.post("/perfil", data={"acao": "password", "atual": "x", "nova": "nova-segura-1", "confirmar": "nova-segura-1"})
        assert u.check_password(PASSWORD)

    def test_password_curta_ou_diferente(self, app):
        u = make_user("ana@exemplo.pt")
        c = app.test_client()
        login(c, "ana@exemplo.pt")
        c.post("/perfil", data={"acao": "password", "atual": PASSWORD, "nova": "curta", "confirmar": "curta"})
        c.post("/perfil", data={"acao": "password", "atual": PASSWORD, "nova": "nova-segura-1", "confirmar": "outra-coisa"})
        assert u.check_password(PASSWORD)

    def test_atualizar_telefone(self, app):
        u = make_user("ana@exemplo.pt")
        c = app.test_client()
        login(c, "ana@exemplo.pt")
        c.post("/perfil", data={"acao": "dados", "telefone": "912345678"})
        assert u.telefone == "912345678"


def test_rate_limit_no_login(make_app):
    app = make_app(RATELIMIT_ENABLED=True)
    c = app.test_client()
    codes = [c.post("/login", data={"email": "x@exemplo.pt", "password": "errada"}).status_code for _ in range(11)]
    assert codes[:10] == [200] * 10
    assert codes[10] == 429


def test_csrf_obrigatorio(make_app):
    app = make_app(WTF_CSRF_ENABLED=True)
    make_user("ana@exemplo.pt")
    r = app.test_client().post("/login", data={"email": "ana@exemplo.pt", "password": PASSWORD})
    assert r.status_code == 400


def test_password_guardada_com_hash(app):
    u = make_user("ana@exemplo.pt")
    assert PASSWORD not in u.password_hash and u.password_hash.startswith(("scrypt:", "pbkdf2:"))
