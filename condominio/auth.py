from functools import wraps
from urllib.parse import urlparse

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required, login_user, logout_user

from werkzeug.security import check_password_hash, generate_password_hash

from . import limiter
from .models import User, db

bp = Blueprint("auth", __name__)

MIN_PASSWORD = 8
# Hash fictício para que o tempo de resposta não revele se o email existe.
_DUMMY_HASH = generate_password_hash("dummy-password-nao-usada")


def admin_required(view):
    @wraps(view)
    @login_required
    def wrapper(*args, **kwargs):
        if not current_user.is_admin:
            abort(403)
        return view(*args, **kwargs)

    return wrapper


def _safe_next(target: str | None) -> str | None:
    if not target:
        return None
    parsed = urlparse(target)
    if parsed.scheme or parsed.netloc or not target.startswith("/") or target.startswith("//"):
        return None
    return target


@bp.route("/login", methods=["GET", "POST"])
@limiter.limit("10 per minute; 50 per hour", methods=["POST"],
               error_message="Demasiadas tentativas. Aguarde alguns minutos.")
def login():
    if current_user.is_authenticated:
        return redirect(url_for("index"))
    if request.method == "POST":
        email = (request.form.get("email") or "").strip().lower()
        password = request.form.get("password") or ""
        user = User.query.filter_by(email=email).first()
        if user is None:
            check_password_hash(_DUMMY_HASH, password)
        elif user.ativo and user.check_password(password):
            login_user(user, remember=bool(request.form.get("remember")))
            return redirect(_safe_next(request.args.get("next")) or url_for("index"))
        flash("Email ou palavra-passe incorretos.", "danger")
    return render_template("auth/login.html")


@bp.route("/entrar", methods=["GET", "POST"])
@limiter.limit("10 per minute; 50 per hour", methods=["POST"],
               error_message="Demasiadas tentativas. Aguarde alguns minutos.")
def entrar():
    """Entrada por link pessoal.

    O token vem no fragmento do URL (/entrar#token), que o browser nunca envia ao servidor: não aparece
    em logs nem no cabeçalho Referer. A página lê-o com JavaScript e envia-o por POST.
    """
    if request.method == "POST":
        token = (request.form.get("token") or "").strip()
        user = None
        if 20 <= len(token) <= 100:
            user = User.query.filter_by(link_token_hash=User.hash_token(token)).first()
        if user and user.ativo and user.tem_link_ativo:
            login_user(user, remember=True)
            return redirect(url_for("index"))
        flash("Link inválido ou expirado. Peça um novo à administração.", "danger")
    return render_template("auth/entrar.html")


@bp.route("/logout", methods=["POST"])
@login_required
def logout():
    logout_user()
    flash("Sessão terminada.", "info")
    return redirect(url_for("auth.login"))


@bp.route("/perfil", methods=["GET", "POST"])
@login_required
def perfil():
    if request.method == "POST" and request.form.get("acao") == "dados":
        current_user.telefone = (request.form.get("telefone") or "").strip()[:30] or None
        db.session.commit()
        flash("Dados atualizados.", "success")
        return redirect(url_for("auth.perfil"))
    if request.method == "POST" and current_user.usa_link:
        abort(400)
    if request.method == "POST":
        atual = request.form.get("atual") or ""
        nova = request.form.get("nova") or ""
        confirmar = request.form.get("confirmar") or ""
        if not current_user.check_password(atual):
            flash("A palavra-passe atual está incorreta.", "danger")
        elif len(nova) < MIN_PASSWORD:
            flash(f"A nova palavra-passe tem de ter pelo menos {MIN_PASSWORD} caracteres.", "danger")
        elif nova != confirmar:
            flash("As palavras-passe não coincidem.", "danger")
        else:
            current_user.set_password(nova)
            db.session.commit()
            login_user(current_user._get_current_object())  # renova a sessão atual; as outras deixam de ser válidas
            flash("Palavra-passe alterada.", "success")
            return redirect(url_for("auth.perfil"))
    return render_template("auth/perfil.html")
