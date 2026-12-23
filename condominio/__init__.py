import os
import secrets
from pathlib import Path

from flask import Flask, g, redirect, render_template, url_for
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_login import LoginManager, current_user
from flask_migrate import Migrate
from flask_wtf.csrf import CSRFProtect
from sqlalchemy.engine import make_url
from werkzeug.middleware.proxy_fix import ProxyFix

from .finance import fmt_euros, periodo_label
from .models import (CATEGORIAS_DESPESA, ESTADOS_OCORRENCIA, METODOS_PAGAMENTO, TIPOS_ACESSO, TIPOS_QUOTA,
                     Condominio, User, db)

csrf = CSRFProtect()
migrate = Migrate()
limiter = Limiter(key_func=get_remote_address, storage_uri="memory://", default_limits=[])
login_manager = LoginManager()
login_manager.login_view = "auth.login"
login_manager.login_message = "Inicie sessão para continuar."
login_manager.login_message_category = "warning"

CDN = "https://cdn.jsdelivr.net"


@login_manager.user_loader
def load_user(session_id: str):
    """O id de sessão inclui parte do hash da palavra-passe: mudá-la termina as outras sessões."""
    uid, _, _ = session_id.partition(":")
    if not uid.isdigit():
        return None
    user = db.session.get(User, int(uid))
    if user is None or not user.ativo or user.get_id() != session_id:
        return None
    return user


def _resolve_secret(app: Flask) -> str:
    secret = os.environ.get("SECRET_KEY")
    if secret:
        return secret
    # Sem SECRET_KEY no ambiente, gera uma e guarda-a em instance/ (fora do git).
    key_file = Path(app.instance_path) / "secret_key"
    if not key_file.exists():
        key_file.write_text(secrets.token_hex(32))
    return key_file.read_text().strip()


def _ensure_sqlite_dir(uri: str) -> None:
    url = make_url(uri)
    if url.get_backend_name() == "sqlite" and url.database and url.database != ":memory:":
        Path(url.database).parent.mkdir(parents=True, exist_ok=True)


def create_app(config: dict | None = None) -> Flask:
    app = Flask(__name__, instance_relative_config=True)
    Path(app.instance_path).mkdir(parents=True, exist_ok=True)

    secure = os.environ.get("SESSION_COOKIE_SECURE", "0") == "1"
    app.config.update(
        SQLALCHEMY_DATABASE_URI=os.environ.get(
            "DATABASE_URL", f"sqlite:///{Path(app.instance_path) / 'condominio.db'}"
        ),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=secure,
        REMEMBER_COOKIE_HTTPONLY=True,
        REMEMBER_COOKIE_SECURE=secure,
        REMEMBER_COOKIE_SAMESITE="Lax",
        RATELIMIT_HEADERS_ENABLED=True,
    )
    if config:
        app.config.update(config)
    if not app.config.get("SECRET_KEY"):
        app.config["SECRET_KEY"] = _resolve_secret(app)
    _ensure_sqlite_dir(app.config["SQLALCHEMY_DATABASE_URI"])

    if os.environ.get("TRUST_PROXY") == "1":
        # Atrás do proxy do Azure/Cloud Run: IP real do cliente (limite de tentativas) e HTTPS.
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    db.init_app(app)
    migrate.init_app(app, db, directory=str(Path(__file__).parent.parent / "migrations"), render_as_batch=True)
    csrf.init_app(app)
    limiter.init_app(app)
    login_manager.init_app(app)

    from .admin import bp as admin_bp
    from .auth import bp as auth_bp
    from .resident import bp as resident_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(admin_bp, url_prefix="/admin")
    app.register_blueprint(resident_bp, url_prefix="/minha")

    app.jinja_env.filters["euros"] = fmt_euros
    app.jinja_env.filters["periodo"] = periodo_label
    app.jinja_env.filters["data"] = lambda d: d.strftime("%d/%m/%Y") if d else "—"
    app.jinja_env.globals.update(
        TIPOS_QUOTA=TIPOS_QUOTA,
        METODOS_PAGAMENTO=METODOS_PAGAMENTO,
        CATEGORIAS_DESPESA=CATEGORIAS_DESPESA,
        ESTADOS_OCORRENCIA=ESTADOS_OCORRENCIA,
        TIPOS_ACESSO=TIPOS_ACESSO,
    )

    @app.before_request
    def csp_nonce():
        g.csp_nonce = secrets.token_urlsafe(16)

    @app.context_processor
    def inject_globals():
        return {
            "condominio": Condominio.get() if current_user.is_authenticated else None,
            "csp_nonce": g.get("csp_nonce", ""),
        }

    @app.after_request
    def security_headers(resp):
        nonce = g.get("csp_nonce", "")
        resp.headers.setdefault("Content-Security-Policy", "; ".join([
            "default-src 'self'",
            f"script-src 'self' 'nonce-{nonce}' {CDN}",
            f"style-src 'self' 'unsafe-inline' {CDN}",
            f"font-src 'self' {CDN}",
            "img-src 'self' data:",
            "connect-src 'self'",
            "form-action 'self'",
            "frame-ancestors 'none'",
            "base-uri 'self'",
            "object-src 'none'",
        ]))
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        if secure:
            resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
        return resp

    @app.route("/")
    def index():
        if not current_user.is_authenticated:
            return redirect(url_for("auth.login"))
        return redirect(url_for("admin.dashboard" if current_user.is_admin else "resident.dashboard"))

    @app.errorhandler(403)
    @app.errorhandler(404)
    @app.errorhandler(429)
    def erro(e):
        mensagens = {403: "Não tem permissão para ver esta página.",
                     404: "Página não encontrada.",
                     429: "Demasiadas tentativas. Aguarde alguns minutos e tente de novo."}
        return render_template("erro.html", codigo=e.code, mensagem=mensagens[e.code]), e.code

    @app.route("/healthz")
    def healthz():
        return {"status": "ok"}

    from .cli import register_cli
    register_cli(app)

    return app
