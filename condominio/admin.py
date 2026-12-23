"""Painel de administração."""
import csv
import io
import re
import secrets
from datetime import date, datetime

import segno
from flask import Blueprint, Response, abort, flash, make_response, redirect, render_template, request, url_for
from markupsafe import Markup
from flask_login import current_user
from sqlalchemy.exc import IntegrityError

from decimal import Decimal, InvalidOperation

from . import finance, grupos
from .auth import MIN_PASSWORD, admin_required
from .models import (ACESSO_LINK, ACESSO_PASSWORD, CATEGORIAS_DESPESA, ESTADOS_OCORRENCIA, METODOS_PAGAMENTO,
                     ROLE_ADMIN, ROLE_CONDOMINO, Aviso, Condominio, ConsumoContador, Contador, Despesa,
                     FechoGrupo, Fracao, Grupo, Ocorrencia, Pagamento, Quota, User, db)

bp = Blueprint("admin", __name__)

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


# ---------- helpers ----------

def _date(field: str, default: date | None = None) -> date:
    raw = (request.form.get(field) or "").strip()
    if not raw:
        if default is not None:
            return default
        raise ValueError("Data em falta")
    try:
        return datetime.strptime(raw, "%Y-%m-%d").date()
    except ValueError as exc:
        raise ValueError("Data inválida") from exc


def _txt(field: str, maxlen: int, required: bool = False) -> str | None:
    v = (request.form.get(field) or "").strip()[:maxlen]
    if required and not v:
        raise ValueError("Preencha todos os campos obrigatórios")
    return v or None


def _int(field: str) -> int:
    try:
        return int(request.form.get(field) or "")
    except ValueError as exc:
        raise ValueError("Valor inválido") from exc


def ano_param() -> int:
    """Ano vindo da query string, limitado a um intervalo razoável."""
    ano = request.args.get("ano", type=int) or date.today().year
    return ano if 2000 <= ano <= 2100 else date.today().year


def _utilizadores_atribuiveis():
    return User.query.filter_by(ativo=True).order_by(User.nome).all()


def _get_or_404(model, oid):
    obj = db.session.get(model, oid)
    if obj is None:
        abort(404)
    return obj


def _csv_safe(v) -> str:
    """Evita injeção de fórmulas ao abrir o CSV no Excel."""
    s = "" if v is None else str(v)
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s


def _csv_response(nome: str, header: list[str], rows) -> Response:
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(header)
    for r in rows:
        w.writerow([_csv_safe(c) for c in r])
    return Response("\ufeff" + buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename={nome}"})


# ---------- dashboard ----------

@bp.route("/")
@admin_required
def dashboard():
    ano = date.today().year
    saldos = finance.saldos_fracoes()
    devedores = sorted([s for s in saldos if s.divida > 0], key=lambda s: s.divida, reverse=True)
    categorias = finance.despesas_por_categoria(ano)
    return render_template(
        "admin/dashboard.html",
        caixa=finance.saldo_caixa(),
        por_pagar=finance.despesas_por_pagar(),
        total_divida=sum(s.divida for s in devedores),
        devedores=devedores,
        n_fracoes=len(saldos),
        totais=finance.totais_ano(ano),
        serie=finance.serie_mensal(12),
        categorias=categorias,
        ano=ano,
        ocorrencias_abertas=Ocorrencia.query.filter(Ocorrencia.estado != "resolvida").count(),
        ultimos_pagamentos=Pagamento.query.order_by(Pagamento.data.desc(), Pagamento.id.desc()).limit(6).all(),
        previsoes=[grupos.previsao(g, ano) for g in Grupo.query.order_by(Grupo.nome).all()],
        hoje=date.today(),
    )


# ---------- frações ----------

@bp.route("/fracoes")
@admin_required
def fracoes():
    saldos = finance.saldos_fracoes()
    soma_perm = sum(s.fracao.permilagem for s in saldos)
    users = _utilizadores_atribuiveis()
    return render_template("admin/fracoes.html", saldos=saldos, soma_perm=soma_perm, users=users)


def _fill_fracao(f: Fracao) -> None:
    f.codigo = _txt("codigo", 20, required=True)
    f.designacao = _txt("designacao", 80, required=True)
    f.tipo = _txt("tipo", 30) or "Habitação"
    try:
        f.permilagem = int(request.form.get("permilagem", ""))
    except ValueError as exc:
        raise ValueError("Permilagem inválida") from exc
    if not 0 < f.permilagem <= 1000:
        raise ValueError("A permilagem tem de estar entre 1 e 1000")
    pid = request.form.get("proprietario_id")
    if pid:
        dono = db.session.get(User, _int("proprietario_id"))
        if dono is None:
            raise ValueError("Condómino inválido")
        f.proprietario_id = dono.id
    else:
        f.proprietario_id = None


@bp.route("/fracoes/nova", methods=["POST"])
@admin_required
def fracao_nova():
    f = Fracao()
    try:
        _fill_fracao(f)
        db.session.add(f)
        db.session.commit()
        flash(f"Fração {f.codigo} criada.", "success")
    except ValueError as e:
        flash(str(e), "danger")
    except IntegrityError:
        db.session.rollback()
        flash("Já existe uma fração com esse código.", "danger")
    return redirect(url_for("admin.fracoes"))


@bp.route("/fracoes/<int:fid>", methods=["GET", "POST"])
@admin_required
def fracao(fid):
    f = _get_or_404(Fracao, fid)
    if request.method == "POST":
        try:
            _fill_fracao(f)
            db.session.commit()
            flash("Fração atualizada.", "success")
        except ValueError as e:
            db.session.rollback()
            flash(str(e), "danger")
        except IntegrityError:
            db.session.rollback()
            flash("Já existe uma fração com esse código.", "danger")
        return redirect(url_for("admin.fracao", fid=fid))
    saldo = next(s for s in finance.saldos_fracoes() if s.fracao.id == fid)
    users = _utilizadores_atribuiveis()
    return render_template("admin/fracao.html", f=f, saldo=saldo, users=users,
                           movimentos=finance.conta_corrente([fid]), hoje=date.today(),
                           previsoes=grupos.previsoes_da_fracao([fid], date.today().year))


@bp.route("/fracoes/<int:fid>/apagar", methods=["POST"])
@admin_required
def fracao_apagar(fid):
    f = _get_or_404(Fracao, fid)
    if f.quotas or f.pagamentos or Contador.query.filter_by(fracao_id=f.id).first():
        flash("Não é possível apagar uma fração com movimentos ou contadores.", "danger")
        return redirect(url_for("admin.fracao", fid=fid))
    db.session.delete(f)
    db.session.commit()
    flash("Fração apagada.", "success")
    return redirect(url_for("admin.fracoes"))


# ---------- condóminos ----------

@bp.route("/condominos")
@admin_required
def condominos():
    users = User.query.order_by(User.role, User.nome).all()
    return render_template("admin/condominos.html", users=users)


def _acesso_pedido() -> str:
    acesso = request.form.get("acesso") or ACESSO_PASSWORD
    if acesso not in (ACESSO_PASSWORD, ACESSO_LINK):
        raise ValueError("Tipo de acesso inválido")
    return acesso


def _mostrar_link(u: User, token: str):
    """Página com o link pessoal (mostrado só nesta resposta; na base de dados fica apenas o hash)."""
    url = url_for("auth.entrar", _external=True) + "#" + token
    qr = segno.make(url, error="m").svg_inline(scale=5, border=2, dark="#111", light="#fff")
    resp = make_response(render_template("admin/link.html", u=u, url=url, qr=Markup(qr)))  # noqa: S704 - SVG gerado pelo segno a partir do nosso URL
    resp.headers["Cache-Control"] = "no-store"
    return resp


@bp.route("/condominos/novo", methods=["POST"])
@admin_required
def condomino_novo():
    try:
        email = (_txt("email", 180, required=True) or "").lower()
        if not EMAIL_RE.match(email):
            raise ValueError("Email inválido")
        u = User(nome=_txt("nome", 120, required=True), email=email, telefone=_txt("telefone", 30),
                 role=ROLE_ADMIN if request.form.get("role") == ROLE_ADMIN else ROLE_CONDOMINO)
        acesso = _acesso_pedido()
        if acesso == ACESSO_LINK:
            if u.role == ROLE_ADMIN:
                raise ValueError("Os administradores têm de usar palavra-passe")
            token = u.definir_acesso_por_link()
            db.session.add(u)
            db.session.commit()
            return _mostrar_link(u, token)
        password = request.form.get("password") or ""
        gerada = not password
        if gerada:
            password = secrets.token_urlsafe(9)
        elif len(password) < MIN_PASSWORD:
            raise ValueError(f"A palavra-passe tem de ter pelo menos {MIN_PASSWORD} caracteres")
        u.set_password(password)
        db.session.add(u)
        db.session.commit()
        if gerada:
            # Mostrada só nesta resposta: não vai para a mensagem flash, que fica no cookie de sessão.
            return render_template("admin/condominos.html",
                                   users=User.query.order_by(User.role, User.nome).all(),
                                   novo_utilizador=u, nova_password=password)
        flash(f"Utilizador {u.nome} criado.", "success")
    except ValueError as e:
        db.session.rollback()
        flash(str(e), "danger")
    except IntegrityError:
        db.session.rollback()
        flash("Já existe um utilizador com esse email.", "danger")
    return redirect(url_for("admin.condominos"))


@bp.route("/condominos/<int:uid>", methods=["POST"])
@admin_required
def condomino_editar(uid):
    u = _get_or_404(User, uid)
    token = None
    try:
        u.nome = _txt("nome", 120, required=True)
        email = (_txt("email", 180, required=True) or "").lower()
        if not EMAIL_RE.match(email):
            raise ValueError("Email inválido")
        u.email = email
        u.telefone = _txt("telefone", 30)
        if u.id != current_user.id:  # não se pode despromover/desativar a si próprio
            u.role = ROLE_ADMIN if request.form.get("role") == ROLE_ADMIN else ROLE_CONDOMINO
            u.ativo = bool(request.form.get("ativo"))
        acesso = _acesso_pedido() if u.id != current_user.id else ACESSO_PASSWORD
        nova = request.form.get("password") or ""
        if acesso == ACESSO_LINK:
            if u.role == ROLE_ADMIN:
                raise ValueError("Os administradores têm de usar palavra-passe")
            if not u.usa_link:
                token = u.definir_acesso_por_link()
        else:
            if u.usa_link and not nova:
                raise ValueError("Para passar a acesso por palavra-passe, defina uma palavra-passe")
            if nova:
                if len(nova) < MIN_PASSWORD:
                    raise ValueError(f"A palavra-passe tem de ter pelo menos {MIN_PASSWORD} caracteres")
                u.set_password(nova)
            u.acesso = ACESSO_PASSWORD
            u.revogar_link()
        db.session.commit()
        if token:
            return _mostrar_link(u, token)
        flash("Utilizador atualizado.", "success")
    except ValueError as e:
        db.session.rollback()
        flash(str(e), "danger")
    except IntegrityError:
        db.session.rollback()
        flash("Já existe um utilizador com esse email.", "danger")
    return redirect(url_for("admin.condominos"))


@bp.route("/condominos/<int:uid>/link", methods=["POST"])
@admin_required
def condomino_novo_link(uid):
    """Gera um novo link pessoal; o anterior e as sessões abertas com ele deixam de funcionar."""
    u = _get_or_404(User, uid)
    if not u.usa_link:
        abort(400)
    token = u.gerar_link_token()
    db.session.commit()
    return _mostrar_link(u, token)


@bp.route("/condominos/<int:uid>/link/revogar", methods=["POST"])
@admin_required
def condomino_revogar_link(uid):
    u = _get_or_404(User, uid)
    if not u.usa_link:
        abort(400)
    u.revogar_link()
    db.session.commit()
    flash(f"Link de {u.nome} revogado. Gere um novo quando quiser voltar a dar acesso.", "success")
    return redirect(url_for("admin.condominos"))


# ---------- quotas ----------

@bp.route("/quotas")
@admin_required
def quotas():
    periodo = request.args.get("periodo") or date.today().strftime("%Y-%m")
    if not re.match(r"^\d{4}-\d{2}$", periodo):
        periodo = date.today().strftime("%Y-%m")
    lista = (Quota.query.filter_by(periodo=periodo).join(Fracao)
             .order_by(Fracao.codigo, Quota.tipo).all())
    periodos = [p for (p,) in db.session.query(Quota.periodo).distinct().order_by(Quota.periodo.desc()).all()]
    cond = Condominio.get()
    mensal = round(cond.orcamento_anual_cents / 12)
    return render_template("admin/quotas.html", lista=lista, periodo=periodo, periodos=periodos,
                           total=sum(q.valor_cents for q in lista), mensal=mensal,
                           fr_mensal=round(mensal * cond.fundo_reserva_pct / 100), hoje=date.today())


@bp.route("/quotas/emitir", methods=["POST"])
@admin_required
def quotas_emitir():
    periodo = request.form.get("periodo") or ""
    if not re.match(r"^\d{4}-\d{2}$", periodo):
        flash("Período inválido.", "danger")
        return redirect(url_for("admin.quotas"))
    if Condominio.get().orcamento_anual_cents <= 0:
        flash("Defina primeiro o orçamento anual na Configuração.", "warning")
        return redirect(url_for("admin.configuracao"))
    n = finance.emitir_quotas_mensais(periodo)
    flash(f"{n} quotas emitidas para {finance.periodo_label(periodo)}." if n
          else "As quotas deste período já tinham sido emitidas.", "success" if n else "info")
    return redirect(url_for("admin.quotas", periodo=periodo))


@bp.route("/quotas/extra", methods=["POST"])
@admin_required
def quotas_extra():
    try:
        desc = _txt("descricao", 200, required=True)
        total = finance.parse_euros(request.form.get("valor"))
        venc = _date("vencimento")
        n = finance.emitir_quota_extra(desc, total, venc)
        flash(f"Quota extraordinária emitida para {n} frações.", "success")
        return redirect(url_for("admin.quotas", periodo=venc.strftime("%Y-%m")))
    except ValueError as e:
        flash(str(e), "danger")
        return redirect(url_for("admin.quotas"))


@bp.route("/quotas/<int:qid>/apagar", methods=["POST"])
@admin_required
def quota_apagar(qid):
    q = _get_or_404(Quota, qid)
    periodo = q.periodo
    db.session.delete(q)
    db.session.commit()
    flash("Quota anulada.", "success")
    return redirect(url_for("admin.quotas", periodo=periodo))


# ---------- pagamentos ----------

@bp.route("/pagamentos")
@admin_required
def pagamentos():
    lista = Pagamento.query.order_by(Pagamento.data.desc(), Pagamento.id.desc()).limit(300).all()
    fracoes_ = Fracao.query.order_by(Fracao.codigo).all()
    saldos = {s.fracao.id: s.divida for s in finance.saldos_fracoes()}
    return render_template("admin/pagamentos.html", lista=lista, fracoes=fracoes_, saldos=saldos,
                           hoje=date.today(), pre=request.args.get("fracao", type=int))


@bp.route("/pagamentos/novo", methods=["POST"])
@admin_required
def pagamento_novo():
    try:
        fid = _int("fracao_id")
        if db.session.get(Fracao, fid) is None:
            raise ValueError("Escolha uma fração")
        metodo = request.form.get("metodo")
        if metodo not in METODOS_PAGAMENTO:
            raise ValueError("Método inválido")
        p = Pagamento(fracao_id=fid, data=_date("data", date.today()),
                      valor_cents=finance.parse_euros(request.form.get("valor")), metodo=metodo,
                      referencia=_txt("referencia", 80), notas=_txt("notas", 255))
        db.session.add(p)
        db.session.commit()
        flash(f"Pagamento de {finance.fmt_euros(p.valor_cents)} registado ({p.fracao.codigo}).", "success")
    except ValueError as e:
        flash(str(e), "danger")
    fid_form = request.form.get("fracao_id", "")
    if request.form.get("voltar") == "fracao" and fid_form.isdigit():
        return redirect(url_for("admin.fracao", fid=int(fid_form)))
    return redirect(url_for("admin.pagamentos"))


@bp.route("/pagamentos/<int:pid>/apagar", methods=["POST"])
@admin_required
def pagamento_apagar(pid):
    db.session.delete(_get_or_404(Pagamento, pid))
    db.session.commit()
    flash("Pagamento apagado.", "success")
    return redirect(url_for("admin.pagamentos"))


# ---------- despesas ----------

@bp.route("/despesas")
@admin_required
def despesas():
    ano = ano_param()
    cat = request.args.get("categoria") or ""
    q = Despesa.query.filter(Despesa.data >= date(ano, 1, 1), Despesa.data <= date(ano, 12, 31))
    if cat:
        q = q.filter_by(categoria=cat)
    lista = q.order_by(Despesa.data.desc(), Despesa.id.desc()).all()
    anos = sorted({d.year for (d,) in db.session.query(Despesa.data).all()} | {date.today().year}, reverse=True)
    return render_template("admin/despesas.html", lista=lista, ano=ano, anos=anos, cat=cat,
                           grupos=Grupo.query.order_by(Grupo.nome).all(),
                           total=sum(d.valor_cents for d in lista),
                           categorias=finance.despesas_por_categoria(ano), hoje=date.today())


def _kwh(field: str) -> Decimal | None:
    raw = (request.form.get(field) or "").strip().replace(" ", "")
    if not raw:
        return None
    try:
        v = finance.parse_decimal_pt(raw)
    except InvalidOperation as exc:
        raise ValueError("kWh inválidos") from exc
    if not v.is_finite() or v < 0 or v > Decimal("10000000"):
        raise ValueError("kWh inválidos")
    return v.quantize(Decimal("0.001"))


def _ano_fechado(d: Despesa) -> bool:
    gid = d.grupo.id if d.grupo is not None else d.grupo_id
    return gid is not None and FechoGrupo.query.filter_by(grupo_id=gid, ano=d.data.year).first() is not None


def _fill_despesa(d: Despesa) -> None:
    if d.id and _ano_fechado(d):
        raise ValueError(f"O ano {d.data.year} deste grupo já está fechado. Anule o fecho antes de alterar a despesa.")
    cat = request.form.get("categoria")
    if cat not in CATEGORIAS_DESPESA:
        raise ValueError("Categoria inválida")
    d.categoria = cat
    d.data = _date("data", date.today())
    d.descricao = _txt("descricao", 255, required=True)
    d.fornecedor = _txt("fornecedor", 120)
    d.valor_cents = finance.parse_euros(request.form.get("valor"))
    d.pago = bool(request.form.get("pago"))
    if d.pago:
        d.data_pagamento = _date("data_pagamento", d.data_pagamento or d.data)
        if d.data_pagamento < d.data:
            raise ValueError("A data de pagamento não pode ser anterior à data da despesa")
    else:
        d.data_pagamento = None
    _fill_grupo_despesa(d)


def _fill_grupo_despesa(d: Despesa) -> None:
    """Grupo de repartição e consumos dos contadores próprios (campos consumo_kwh_<id> / consumo_eur_<id>)."""
    gid = request.form.get("grupo_id") or ""
    if not gid:
        d.grupo, d.kwh_total = None, None
        d.consumos = []
        return
    grupo = db.session.get(Grupo, _int("grupo_id"))
    if grupo is None:
        raise ValueError("Grupo inválido")
    d.grupo = grupo
    d.kwh_total = _kwh("kwh_total")
    consumos = []
    for c in grupo.contadores:
        kwh = _kwh(f"consumo_kwh_{c.id}")
        raw_eur = (request.form.get(f"consumo_eur_{c.id}") or "").strip()
        eur = finance.parse_euros(raw_eur, permitir_zero=True) if raw_eur else None
        if kwh is None and eur is None:
            continue
        consumos.append(ConsumoContador(contador=c, kwh=kwh, valor_cents=eur))
    d.consumos = consumos
    if _ano_fechado(d):
        raise ValueError(f"O ano {d.data.year} deste grupo já está fechado.")
    grupos.validar_despesa_grupo(d)


@bp.route("/despesas/nova", methods=["POST"])
@admin_required
def despesa_nova():
    d = Despesa()
    try:
        with db.session.no_autoflush:
            _fill_despesa(d)
        db.session.add(d)
        db.session.commit()
        flash("Despesa registada.", "success")
    except ValueError as e:
        db.session.rollback()
        flash(str(e), "danger")
    return redirect(url_for("admin.despesas"))


@bp.route("/despesas/<int:did>", methods=["POST"])
@admin_required
def despesa_editar(did):
    d = _get_or_404(Despesa, did)
    try:
        with db.session.no_autoflush:
            _fill_despesa(d)
        db.session.commit()
        flash("Despesa atualizada.", "success")
    except ValueError as e:
        db.session.rollback()
        flash(str(e), "danger")
    return redirect(url_for("admin.despesas", ano=d.data.year))


@bp.route("/despesas/<int:did>/apagar", methods=["POST"])
@admin_required
def despesa_apagar(did):
    d = _get_or_404(Despesa, did)
    if _ano_fechado(d):
        flash(f"O ano {d.data.year} deste grupo já está fechado. Anule o fecho antes de apagar a despesa.", "danger")
        return redirect(url_for("admin.despesas", ano=d.data.year))
    db.session.delete(d)
    db.session.commit()
    flash("Despesa apagada.", "success")
    return redirect(url_for("admin.despesas"))


# ---------- grupos de repartição ----------

@bp.route("/grupos")
@admin_required
def grupos_lista():
    ano = ano_param()
    lista = Grupo.query.order_by(Grupo.nome).all()
    return render_template("admin/grupos.html", ano=ano, previsoes=[grupos.previsao(g, ano) for g in lista],
                           fracoes=Fracao.query.order_by(Fracao.codigo).all(), hoje=date.today(),
                           anos=sorted({d.year for (d,) in db.session.query(Despesa.data).filter(Despesa.grupo_id.isnot(None))}
                                       | {date.today().year}, reverse=True))


def _fill_grupo(g: Grupo) -> None:
    g.nome = _txt("nome", 80, required=True)
    g.descricao = _txt("descricao", 255)
    ids = [int(x) for x in request.form.getlist("fracoes") if x.isdigit()]
    g.fracoes = Fracao.query.filter(Fracao.id.in_(ids)).all() if ids else []
    if not g.fracoes:
        raise ValueError("Escolha pelo menos uma fração para o grupo")


@bp.route("/grupos/novo", methods=["POST"])
@admin_required
def grupo_novo():
    g = Grupo()
    try:
        _fill_grupo(g)
        db.session.add(g)
        db.session.commit()
        flash(f"Grupo {g.nome} criado.", "success")
    except ValueError as e:
        db.session.rollback()
        flash(str(e), "danger")
    except IntegrityError:
        db.session.rollback()
        flash("Já existe um grupo com esse nome.", "danger")
    return redirect(url_for("admin.grupos_lista"))


@bp.route("/grupos/<int:gid>", methods=["POST"])
@admin_required
def grupo_editar(gid):
    g = _get_or_404(Grupo, gid)
    try:
        _fill_grupo(g)
        db.session.commit()
        flash("Grupo atualizado.", "success")
    except ValueError as e:
        db.session.rollback()
        flash(str(e), "danger")
    except IntegrityError:
        db.session.rollback()
        flash("Já existe um grupo com esse nome.", "danger")
    return redirect(url_for("admin.grupos_lista"))


@bp.route("/grupos/<int:gid>/apagar", methods=["POST"])
@admin_required
def grupo_apagar(gid):
    g = _get_or_404(Grupo, gid)
    if g.despesas or g.fechos:
        flash("Não é possível apagar um grupo com despesas ou fechos.", "danger")
    else:
        db.session.delete(g)
        db.session.commit()
        flash("Grupo apagado.", "success")
    return redirect(url_for("admin.grupos_lista"))


@bp.route("/grupos/<int:gid>/contadores", methods=["POST"])
@admin_required
def contador_novo(gid):
    g = _get_or_404(Grupo, gid)
    try:
        f = db.session.get(Fracao, _int("fracao_id"))
        if f is None or f not in g.fracoes:
            raise ValueError("A fração do contador tem de pertencer ao grupo")
        db.session.add(Contador(nome=_txt("nome", 80, required=True), grupo_id=g.id, fracao_id=f.id))
        db.session.commit()
        flash("Contador adicionado.", "success")
    except ValueError as e:
        flash(str(e), "danger")
    return redirect(url_for("admin.grupos_lista"))


@bp.route("/contadores/<int:cid>/apagar", methods=["POST"])
@admin_required
def contador_apagar(cid):
    c = _get_or_404(Contador, cid)
    if c.consumos:
        flash("Não é possível apagar um contador com leituras registadas.", "danger")
    else:
        db.session.delete(c)
        db.session.commit()
        flash("Contador apagado.", "success")
    return redirect(url_for("admin.grupos_lista"))


@bp.route("/grupos/<int:gid>/fechar", methods=["POST"])
@admin_required
def grupo_fechar(gid):
    g = _get_or_404(Grupo, gid)
    try:
        ano = _int("ano")
        if not 2000 <= ano <= 2100:
            raise ValueError("Ano inválido")
        fecho = grupos.fechar_ano(g, ano, _date("vencimento"))
        flash(f"Ano {ano} de {g.nome} fechado: {len(fecho.quotas)} quotas de acerto emitidas.", "success")
    except ValueError as e:
        db.session.rollback()
        flash(str(e), "danger")
    return redirect(url_for("admin.grupos_lista", ano=request.form.get("ano")))


@bp.route("/fechos/<int:fid>/anular", methods=["POST"])
@admin_required
def fecho_anular(fid):
    f = _get_or_404(FechoGrupo, fid)
    ano, nome = f.ano, f.grupo.nome
    grupos.anular_fecho(f)
    flash(f"Fecho de {ano} de {nome} anulado; as quotas de acerto foram removidas.", "success")
    return redirect(url_for("admin.grupos_lista", ano=ano))


# ---------- avisos ----------

@bp.route("/avisos", methods=["GET", "POST"])
@admin_required
def avisos():
    if request.method == "POST":
        try:
            db.session.add(Aviso(titulo=_txt("titulo", 160, required=True), corpo=_txt("corpo", 5000, required=True),
                                 fixado=bool(request.form.get("fixado")), autor_id=current_user.id))
            db.session.commit()
            flash("Aviso publicado.", "success")
        except ValueError as e:
            flash(str(e), "danger")
        return redirect(url_for("admin.avisos"))
    lista = Aviso.query.order_by(Aviso.fixado.desc(), Aviso.criado_em.desc()).all()
    return render_template("admin/avisos.html", lista=lista)


@bp.route("/avisos/<int:aid>/apagar", methods=["POST"])
@admin_required
def aviso_apagar(aid):
    db.session.delete(_get_or_404(Aviso, aid))
    db.session.commit()
    flash("Aviso apagado.", "success")
    return redirect(url_for("admin.avisos"))


# ---------- ocorrências ----------

@bp.route("/ocorrencias")
@admin_required
def ocorrencias():
    lista = Ocorrencia.query.order_by(
        db.case((Ocorrencia.estado == "resolvida", 1), else_=0), Ocorrencia.criado_em.desc()).all()
    return render_template("admin/ocorrencias.html", lista=lista)


@bp.route("/ocorrencias/<int:oid>", methods=["POST"])
@admin_required
def ocorrencia_editar(oid):
    o = _get_or_404(Ocorrencia, oid)
    estado = request.form.get("estado")
    if estado in ESTADOS_OCORRENCIA:
        o.estado = estado
    o.resposta = _txt("resposta", 5000)
    db.session.commit()
    flash("Ocorrência atualizada.", "success")
    return redirect(url_for("admin.ocorrencias"))


# ---------- configuração ----------

@bp.route("/configuracao", methods=["GET", "POST"])
@admin_required
def configuracao():
    c = Condominio.get()
    if request.method == "POST":
        try:
            c.nome = _txt("nome", 160, required=True)
            c.morada = _txt("morada", 255)
            c.nif = _txt("nif", 20)
            c.iban = _txt("iban", 40)
            c.orcamento_anual_cents = finance.parse_euros(request.form.get("orcamento") or "0", permitir_zero=True)
            c.saldo_inicial_cents = finance.parse_euros(request.form.get("saldo_inicial") or "0",
                                                        permitir_zero=True, permitir_negativo=True)
            pct = int(request.form.get("fundo_reserva_pct") or 10)
            if not 0 <= pct <= 100:
                raise ValueError("Percentagem do fundo de reserva inválida")
            c.fundo_reserva_pct = pct
            dia = int(request.form.get("dia_vencimento") or 8)
            if not 1 <= dia <= 28:
                raise ValueError("O dia de vencimento tem de estar entre 1 e 28")
            c.dia_vencimento = dia
            db.session.commit()
            flash("Configuração guardada.", "success")
        except ValueError as e:
            db.session.rollback()
            flash(str(e), "danger")
        return redirect(url_for("admin.configuracao"))
    return render_template("admin/configuracao.html", c=c)


# ---------- exportações ----------

@bp.route("/exportar/devedores.csv")
@admin_required
def export_devedores():
    rows = [(s.fracao.codigo, s.fracao.designacao, s.fracao.proprietario.nome if s.fracao.proprietario else "",
             f"{s.divida / 100:.2f}".replace(".", ","), s.vencido_desde.isoformat() if s.vencido_desde else "")
            for s in finance.saldos_fracoes() if s.divida > 0]
    return _csv_response("devedores.csv", ["Fração", "Designação", "Condómino", "Em dívida (€)", "Vencido desde"], rows)


@bp.route("/exportar/despesas.csv")
@admin_required
def export_despesas():
    ano = ano_param()
    lista = Despesa.query.filter(Despesa.data >= date(ano, 1, 1), Despesa.data <= date(ano, 12, 31)) \
        .order_by(Despesa.data).all()
    rows = [(d.data.isoformat(), d.categoria, d.fornecedor or "", d.descricao,
             f"{d.valor_cents / 100:.2f}".replace(".", ","), "Sim" if d.pago else "Não") for d in lista]
    return _csv_response(f"despesas_{ano}.csv", ["Data", "Categoria", "Fornecedor", "Descrição", "Valor (€)", "Pago"], rows)
