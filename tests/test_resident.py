"""Área do condómino."""
from datetime import date, timedelta

from condominio.models import Aviso, Ocorrencia, Pagamento, Quota, db

from .conftest import login, make_fracao, make_user


def _setup(app, divida=0):
    u = make_user("ana@exemplo.pt", "Ana Silva")
    f = make_fracao("A", 1000, dono=u, designacao="R/C Esq.")
    if divida:
        db.session.add(Quota(fracao_id=f.id, valor_cents=divida, vencimento=date.today() - timedelta(days=3),
                             periodo="2026-01", tipo="ordinaria", descricao="Quota vencida"))
        db.session.commit()
    c = app.test_client()
    login(c, "ana@exemplo.pt")
    return c, u, f


def test_dashboard_em_dia(app):
    c, *_ = _setup(app)
    html = c.get("/minha/").get_data(as_text=True)
    assert "Olá, Ana" in html and "Em dia" in html


def test_dashboard_em_divida_mostra_iban(app):
    from condominio.models import Condominio
    Condominio.get().iban = "PT50 1234"
    db.session.commit()
    c, *_ = _setup(app, divida=5_000)
    html = c.get("/minha/").get_data(as_text=True)
    assert "Em dívida" in html and "50,00" in html and "PT50 1234" in html


def test_proxima_quota(app):
    c, u, f = _setup(app)
    db.session.add(Quota(fracao_id=f.id, valor_cents=7_700, vencimento=date.today() + timedelta(days=9),
                         periodo="2099-01", tipo="ordinaria", descricao="Próxima"))
    db.session.commit()
    assert "77,00" in c.get("/minha/").get_data(as_text=True)


def test_conta_corrente_coerente(app):
    c, u, f = _setup(app, divida=1_000)
    db.session.add(Pagamento(fracao_id=f.id, valor_cents=1_000, metodo="mbway"))
    db.session.add(Quota(fracao_id=f.id, valor_cents=1_000, vencimento=date.today() + timedelta(days=9),
                         periodo="2099-01", tipo="ordinaria", descricao="Futura"))
    db.session.commit()
    html = c.get("/minha/conta").get_data(as_text=True)
    assert "Em dia" in html and "a vencer" in html


def test_reportar_ocorrencia(app):
    c, u, _ = _setup(app)
    c.post("/minha/ocorrencias", data={"titulo": "Elevador parado", "descricao": "Desde ontem"})
    o = Ocorrencia.query.one()
    assert o.autor_id == u.id and o.estado == "aberta"
    assert "Elevador parado" in c.get("/minha/ocorrencias").get_data(as_text=True)


def test_ocorrencia_incompleta(app):
    c, *_ = _setup(app)
    c.post("/minha/ocorrencias", data={"titulo": "", "descricao": "x"})
    assert Ocorrencia.query.count() == 0


def test_so_ve_as_suas_ocorrencias(app):
    c, *_ = _setup(app)
    outro = make_user("outro@exemplo.pt")
    db.session.add(Ocorrencia(titulo="Segredo do vizinho", descricao="x", autor_id=outro.id))
    db.session.commit()
    assert "Segredo do vizinho" not in c.get("/minha/ocorrencias").get_data(as_text=True)


def test_ve_avisos(app):
    c, *_ = _setup(app)
    db.session.add(Aviso(titulo="Limpeza da garagem", corpo="Terça"))
    db.session.commit()
    assert "Limpeza da garagem" in c.get("/minha/avisos").get_data(as_text=True)


def test_despesas_ano_invalido(app):
    c, *_ = _setup(app)
    assert c.get("/minha/despesas?ano=99999").status_code == 200


def test_xss_escapado(app):
    c, *_ = _setup(app)
    c.post("/minha/ocorrencias", data={"titulo": "<script>alert(1)</script>", "descricao": "x"})
    html = c.get("/minha/ocorrencias").get_data(as_text=True)
    assert "<script>alert(1)</script>" not in html and "&lt;script&gt;" in html
