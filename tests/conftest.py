import shutil
from datetime import date, timedelta

import pytest
from flask import g

from condominio import create_app, limiter
from condominio.cli import seed_demo
from condominio.models import ROLE_ADMIN, Condominio, Fracao, User, db

PASSWORD = "demo1234"


def _make_app(tmp_path, **extra):
    config = {
        "TESTING": True,
        "WTF_CSRF_ENABLED": False,
        "RATELIMIT_ENABLED": False,
        "SECRET_KEY": "test-secret",
        "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'test.db'}",
    }
    config.update(extra)
    app = create_app(config)

    @app.before_request
    def _pedido_isolado():
        # As fixtures mantêm um app context aberto entre pedidos (para os testes usarem a BD);
        # em produção cada pedido tem o seu. Sem isto o Flask-Login reutilizaria o utilizador do pedido anterior.
        g.pop("_login_user", None)

    if app.config["RATELIMIT_ENABLED"]:
        with app.app_context():
            limiter.reset()
    return app


@pytest.fixture()
def app(tmp_path):
    """App com base de dados vazia (só as tabelas)."""
    app = _make_app(tmp_path)
    with app.app_context():
        db.create_all()
        yield app
        db.session.remove()


@pytest.fixture(scope="session")
def _demo_db(tmp_path_factory):
    """Gera a base de dados de exemplo uma só vez; cada teste usa uma cópia."""
    pasta = tmp_path_factory.mktemp("demo")
    app = _make_app(pasta)
    with app.app_context():
        db.create_all()
        seed_demo(date.today())
        db.session.remove()
        db.engine.dispose()
    return pasta / "test.db"


@pytest.fixture()
def demo_app(tmp_path, _demo_db):
    """App com os dados de exemplo (10 frações, 12 meses de movimentos)."""
    shutil.copy(_demo_db, tmp_path / "test.db")
    app = _make_app(tmp_path)
    with app.app_context():
        yield app
        db.session.remove()


@pytest.fixture()
def make_app(tmp_path):
    """Fábrica para testes que precisam de configuração própria (CSRF, rate limit)."""
    created = []

    def factory(**extra):
        app = _make_app(tmp_path, **extra)
        ctx = app.app_context()
        ctx.push()
        db.create_all()
        created.append(ctx)
        return app

    yield factory
    for ctx in created:
        db.session.remove()
        ctx.pop()


# ---------- fábricas de dados ----------

def make_user(email="user@exemplo.pt", nome="Utilizador", admin=False, ativo=True, password=PASSWORD):
    u = User(nome=nome, email=email, role=ROLE_ADMIN if admin else "condomino", ativo=ativo)
    u.set_password(password)
    db.session.add(u)
    db.session.commit()
    return u


def make_fracao(codigo="A", permilagem=500, dono=None, designacao=None):
    f = Fracao(codigo=codigo, designacao=designacao or f"Fração {codigo}", permilagem=permilagem,
               proprietario_id=dono.id if dono else None)
    db.session.add(f)
    db.session.commit()
    return f


def configurar(orcamento_cents=120_000, fr_pct=10, saldo_inicial=0, dia=8):
    c = Condominio.get()
    c.orcamento_anual_cents = orcamento_cents
    c.fundo_reserva_pct = fr_pct
    c.saldo_inicial_cents = saldo_inicial
    c.dia_vencimento = dia
    db.session.commit()
    return c


def login(client, email, password=PASSWORD):
    return client.post("/login", data={"email": email, "password": password}, follow_redirects=True)


def dias(n: int) -> date:
    return date.today() + timedelta(days=n)
