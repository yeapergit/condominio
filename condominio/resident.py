"""Área do condómino: só vê as suas frações, avisos, despesas do condomínio e as suas ocorrências."""
from datetime import date

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from . import finance, grupos
from .admin import ano_param
from .models import Aviso, Despesa, Ocorrencia, Quota, db

bp = Blueprint("resident", __name__)


def _minhas_ids() -> list[int]:
    return [f.id for f in current_user.fracoes]


@bp.route("/")
@login_required
def dashboard():
    ids = _minhas_ids()
    saldos = [s for s in finance.saldos_fracoes() if s.fracao.id in ids]
    proxima = (Quota.query.filter(Quota.fracao_id.in_(ids), Quota.vencimento > date.today())
               .order_by(Quota.vencimento).all()) if ids else []
    proxima_data = proxima[0].vencimento if proxima else None
    proxima_valor = sum(q.valor_cents for q in proxima if q.vencimento == proxima_data)
    ano = date.today().year
    return render_template(
        "resident/dashboard.html",
        saldos=saldos,
        divida=sum(s.divida for s in saldos),
        proxima_data=proxima_data,
        proxima_valor=proxima_valor,
        movimentos=finance.conta_corrente(ids)[:8] if ids else [],
        avisos=Aviso.query.order_by(Aviso.fixado.desc(), Aviso.criado_em.desc()).limit(4).all(),
        caixa=finance.saldo_caixa(),
        totais=finance.totais_ano(ano),
        categorias=finance.despesas_por_categoria(ano),
        ano=ano,
        previsoes=grupos.previsoes_da_fracao(ids, ano) if ids else [],
    )


@bp.route("/conta")
@login_required
def conta():
    ids = _minhas_ids()
    return render_template("resident/conta.html", movimentos=finance.conta_corrente(ids) if ids else [],
                           saldos=[s for s in finance.saldos_fracoes() if s.fracao.id in ids])


@bp.route("/despesas")
@login_required
def despesas():
    ano = ano_param()
    lista = (Despesa.query.filter(Despesa.data >= date(ano, 1, 1), Despesa.data <= date(ano, 12, 31))
             .order_by(Despesa.data.desc()).all())
    anos = sorted({d.year for (d,) in db.session.query(Despesa.data).all()} | {date.today().year}, reverse=True)
    return render_template("resident/despesas.html", lista=lista, ano=ano, anos=anos,
                           total=sum(d.valor_cents for d in lista),
                           categorias=finance.despesas_por_categoria(ano))


@bp.route("/avisos")
@login_required
def avisos():
    return render_template("resident/avisos.html",
                           lista=Aviso.query.order_by(Aviso.fixado.desc(), Aviso.criado_em.desc()).all())


@bp.route("/ocorrencias", methods=["GET", "POST"])
@login_required
def ocorrencias():
    if request.method == "POST":
        titulo = (request.form.get("titulo") or "").strip()[:160]
        descricao = (request.form.get("descricao") or "").strip()[:5000]
        if not titulo or not descricao:
            flash("Preencha o título e a descrição.", "danger")
        else:
            db.session.add(Ocorrencia(titulo=titulo, descricao=descricao, autor_id=current_user.id))
            db.session.commit()
            flash("Ocorrência enviada à administração.", "success")
        return redirect(url_for("resident.ocorrencias"))
    lista = Ocorrencia.query.filter_by(autor_id=current_user.id).order_by(Ocorrencia.criado_em.desc()).all()
    return render_template("resident/ocorrencias.html", lista=lista)
