"""Testes gerais da aplicação: arranque, cabeçalhos, erros, CLI e migrações."""
import re
from pathlib import Path

from condominio import create_app
from condominio.models import Fracao, Quota, User, db

from .conftest import login


def test_healthz(app):
    r = app.test_client().get("/healthz")
    assert r.status_code == 200 and r.json == {"status": "ok"}


def test_cabecalhos_de_seguranca(app):
    r = app.test_client().get("/login")
    csp = r.headers["Content-Security-Policy"]
    assert "default-src 'self'" in csp and "frame-ancestors 'none'" in csp and "'unsafe-eval'" not in csp
    assert r.headers["X-Frame-Options"] == "DENY"
    assert r.headers["X-Content-Type-Options"] == "nosniff"


def test_scripts_inline_tem_nonce(demo_app):
    c = demo_app.test_client()
    login(c, "admin@exemplo.pt")
    r = c.get("/admin/")
    nonce = re.search(r"'nonce-([^']+)'", r.headers["Content-Security-Policy"]).group(1)
    html = r.get_data(as_text=True)
    inline = re.findall(r"<script(?![^>]*\bsrc=)([^>]*)>", html)
    assert inline and all(f'nonce="{nonce}"' in attrs for attrs in inline)
    assert "onchange=" not in html and "onclick=" not in html


def test_nonce_muda_por_pedido(app):
    c = app.test_client()
    a = c.get("/login").headers["Content-Security-Policy"]
    b = c.get("/login").headers["Content-Security-Policy"]
    assert a != b


def test_pagina_404(app):
    r = app.test_client().get("/nao-existe")
    assert r.status_code == 404 and "Página não encontrada" in r.get_data(as_text=True)


def test_hsts_so_com_cookies_seguros(tmp_path, monkeypatch):
    monkeypatch.setenv("SESSION_COOKIE_SECURE", "1")
    app = create_app({"TESTING": True, "SECRET_KEY": "x", "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'h.db'}"})
    assert "Strict-Transport-Security" in app.test_client().get("/healthz").headers
    assert app.config["REMEMBER_COOKIE_SECURE"] is True


def test_secret_key_persistida(tmp_path, monkeypatch):
    monkeypatch.delenv("SECRET_KEY", raising=False)
    cfg = {"TESTING": True, "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 's.db'}"}
    a = create_app(cfg).config["SECRET_KEY"]
    b = create_app(cfg).config["SECRET_KEY"]
    assert a == b and len(a) >= 32


def test_cria_pasta_da_base_de_dados(tmp_path):
    destino = tmp_path / "dados" / "sub" / "c.db"
    create_app({"TESTING": True, "SECRET_KEY": "x", "SQLALCHEMY_DATABASE_URI": f"sqlite:///{destino}"})
    assert destino.parent.is_dir()


def test_proxy_fix(tmp_path, monkeypatch):
    monkeypatch.setenv("TRUST_PROXY", "1")
    app = create_app({"TESTING": True, "SECRET_KEY": "x", "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'p.db'}"})

    @app.route("/_ip")
    def _ip():
        from flask import request
        return request.remote_addr

    r = app.test_client().get("/_ip", headers={"X-Forwarded-For": "203.0.113.7"})
    assert r.get_data(as_text=True) == "203.0.113.7"


def test_paginas_renderizam_com_dados_de_exemplo(demo_app):
    admin = demo_app.test_client()
    login(admin, "admin@exemplo.pt")
    for url in ["/admin/", "/admin/fracoes", "/admin/quotas", "/admin/pagamentos", "/admin/despesas",
                "/admin/condominos", "/admin/avisos", "/admin/ocorrencias", "/admin/configuracao", "/perfil",
                f"/admin/fracoes/{Fracao.query.first().id}"]:
        assert admin.get(url).status_code == 200, url
    ana = demo_app.test_client()
    login(ana, "ana@exemplo.pt")
    for url in ["/minha/", "/minha/conta", "/minha/despesas", "/minha/avisos", "/minha/ocorrencias"]:
        assert ana.get(url).status_code == 200, url


class TestCli:
    def test_dados_exemplo_e_reset(self, app):
        runner = app.test_cli_runner()
        r = runner.invoke(args=["dados-exemplo"])
        assert r.exit_code == 0 and User.query.count() == 11
        assert runner.invoke(args=["dados-exemplo"]).exit_code != 0  # já tem dados
        assert runner.invoke(args=["dados-exemplo", "--reset"]).exit_code == 0
        assert User.query.count() == 11 and Fracao.query.count() == 10 and Quota.query.count() > 0

    def test_criar_admin(self, app):
        r = app.test_cli_runner().invoke(args=["criar-admin", "--nome", "Eu", "--email", "Eu@Exemplo.pt",
                                               "--password", "segura123"])
        u = User.query.one()
        assert r.exit_code == 0 and u.is_admin and u.email == "eu@exemplo.pt" and u.check_password("segura123")

    def test_criar_admin_duplicado(self, app):
        args = ["criar-admin", "--nome", "Eu", "--email", "eu@exemplo.pt", "--password", "segura123"]
        app.test_cli_runner().invoke(args=args)
        assert app.test_cli_runner().invoke(args=args).exit_code != 0


def test_migracoes_correspondem_aos_modelos(tmp_path):
    """`flask db upgrade` numa base vazia cria o mesmo esquema que os modelos (não há migração em falta)."""
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext
    from flask_migrate import upgrade

    app = create_app({"TESTING": True, "SECRET_KEY": "x", "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'm.db'}"})
    with app.app_context():
        upgrade(directory=str(Path(__file__).parent.parent / "migrations"))
        with db.engine.connect() as conn:
            diff = compare_metadata(MigrationContext.configure(conn), db.metadata)
        assert diff == [], f"Falta gerar uma migração: {diff}"
