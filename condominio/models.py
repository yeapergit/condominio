"""Modelos de dados. Valores monetários guardados em cêntimos (inteiros) para evitar erros de arredondamento."""
import hashlib
import secrets
from datetime import date, datetime, timezone

from flask_login import UserMixin
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import check_password_hash, generate_password_hash

db = SQLAlchemy()


def _agora() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)

ROLE_ADMIN = "admin"
ROLE_CONDOMINO = "condomino"

TIPOS_QUOTA = {
    "ordinaria": "Quota ordinária",
    "fundo_reserva": "Fundo comum de reserva",
    "extra": "Quota extraordinária",
    "rateio": "Acerto de despesas de grupo",
}

ACESSO_PASSWORD = "password"  # noqa: S105 - tipo de acesso, não é uma palavra-passe
ACESSO_LINK = "link"
TIPOS_ACESSO = {ACESSO_PASSWORD: "Email + palavra-passe", ACESSO_LINK: "Link pessoal (sem palavra-passe)"}

METODOS_PAGAMENTO = {
    "transferencia": "Transferência",
    "mbway": "MB WAY",
    "multibanco": "Multibanco",
    "numerario": "Numerário",
    "cheque": "Cheque",
}

CATEGORIAS_DESPESA = [
    "Limpeza",
    "Eletricidade",
    "Água",
    "Elevador",
    "Seguro",
    "Manutenção",
    "Obras",
    "Administração",
    "Jardinagem",
    "Outros",
]

ESTADOS_OCORRENCIA = {
    "aberta": "Aberta",
    "em_curso": "Em curso",
    "resolvida": "Resolvida",
}


class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    nome = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(180), unique=True, nullable=False, index=True)
    telefone = db.Column(db.String(30))
    password_hash = db.Column(db.String(256), nullable=False)
    role = db.Column(db.String(20), nullable=False, default=ROLE_CONDOMINO)
    ativo = db.Column(db.Boolean, nullable=False, default=True)
    criado_em = db.Column(db.DateTime, nullable=False, default=_agora)
    acesso = db.Column(db.String(10), nullable=False, default=ACESSO_PASSWORD, server_default=ACESSO_PASSWORD)
    # Só se guarda o hash (SHA-256) do token do link pessoal; o token em claro é mostrado uma vez.
    link_token_hash = db.Column(db.String(64), unique=True, index=True)
    link_criado_em = db.Column(db.DateTime)

    fracoes = db.relationship("Fracao", back_populates="proprietario", order_by="Fracao.codigo")

    def set_password(self, password: str) -> None:
        self.password_hash = generate_password_hash(password)

    def check_password(self, password: str) -> bool:
        return check_password_hash(self.password_hash, password)

    @property
    def is_admin(self) -> bool:
        return self.role == ROLE_ADMIN

    @property
    def is_active(self) -> bool:  # Flask-Login
        return self.ativo

    def get_id(self) -> str:
        """Id guardado na sessão. Depende das credenciais: mudar a palavra-passe ou o link termina as outras sessões."""
        marca = hashlib.sha256(f"{self.password_hash}|{self.link_token_hash or ''}".encode()).hexdigest()[:16]
        return f"{self.id}:{marca}"

    @property
    def usa_link(self) -> bool:
        return self.acesso == ACESSO_LINK

    @property
    def tem_link_ativo(self) -> bool:
        return self.usa_link and bool(self.link_token_hash)

    @staticmethod
    def hash_token(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    def gerar_link_token(self) -> str:
        """Cria (ou substitui) o token do link pessoal e devolve-o em claro. O anterior deixa de funcionar."""
        token = secrets.token_urlsafe(32)
        self.link_token_hash = self.hash_token(token)
        self.link_criado_em = _agora()
        return token

    def revogar_link(self) -> None:
        self.link_token_hash = None
        self.link_criado_em = None

    def definir_acesso_por_link(self) -> str:
        """Passa a conta para acesso por link: a palavra-passe fica aleatória (inutilizável)."""
        self.acesso = ACESSO_LINK
        self.set_password(secrets.token_urlsafe(32))
        return self.gerar_link_token()


class Fracao(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    codigo = db.Column(db.String(20), unique=True, nullable=False)  # ex.: "A", "B"
    designacao = db.Column(db.String(80), nullable=False)  # ex.: "R/C Esq."
    tipo = db.Column(db.String(30), nullable=False, default="Habitação")
    permilagem = db.Column(db.Integer, nullable=False)  # soma de todas = 1000
    proprietario_id = db.Column(db.Integer, db.ForeignKey("user.id"))

    proprietario = db.relationship("User", back_populates="fracoes")
    quotas = db.relationship("Quota", back_populates="fracao", cascade="all, delete-orphan")
    pagamentos = db.relationship("Pagamento", back_populates="fracao", cascade="all, delete-orphan")

    @property
    def label(self) -> str:
        return f"{self.codigo} · {self.designacao}"


class Quota(db.Model):
    """Valor emitido (debitado) a uma fração."""

    id = db.Column(db.Integer, primary_key=True)
    fracao_id = db.Column(db.Integer, db.ForeignKey("fracao.id"), nullable=False, index=True)
    periodo = db.Column(db.String(7), nullable=False)  # AAAA-MM
    tipo = db.Column(db.String(20), nullable=False, default="ordinaria")
    descricao = db.Column(db.String(200), nullable=False)
    valor_cents = db.Column(db.Integer, nullable=False)
    vencimento = db.Column(db.Date, nullable=False)

    fecho_id = db.Column(db.Integer, db.ForeignKey("fecho_grupo.id"), index=True)

    fracao = db.relationship("Fracao", back_populates="quotas")
    fecho = db.relationship("FechoGrupo", back_populates="quotas")

    __table_args__ = (
        db.UniqueConstraint("fracao_id", "periodo", "tipo", "descricao", name="uq_quota"),
    )


class Pagamento(db.Model):
    """Valor recebido (creditado) de uma fração."""

    id = db.Column(db.Integer, primary_key=True)
    fracao_id = db.Column(db.Integer, db.ForeignKey("fracao.id"), nullable=False, index=True)
    data = db.Column(db.Date, nullable=False, default=date.today)
    valor_cents = db.Column(db.Integer, nullable=False)
    metodo = db.Column(db.String(20), nullable=False, default="transferencia")
    referencia = db.Column(db.String(80))
    notas = db.Column(db.String(255))

    fracao = db.relationship("Fracao", back_populates="pagamentos")


class Despesa(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    data = db.Column(db.Date, nullable=False, default=date.today)
    categoria = db.Column(db.String(40), nullable=False)
    fornecedor = db.Column(db.String(120))
    descricao = db.Column(db.String(255), nullable=False)
    valor_cents = db.Column(db.Integer, nullable=False)
    pago = db.Column(db.Boolean, nullable=False, default=True)
    data_pagamento = db.Column(db.Date)  # quando saiu da caixa (se vazio e paga, usa-se `data`)
    # Despesa de um grupo (ex.: garagem): é paga pela caixa e cobrada só às frações do grupo no fecho anual.
    grupo_id = db.Column(db.Integer, db.ForeignKey("grupo.id"), index=True)
    kwh_total = db.Column(db.Numeric(12, 3))  # kWh da fatura, para calcular o preço médio

    grupo = db.relationship("Grupo", back_populates="despesas")
    consumos = db.relationship("ConsumoContador", back_populates="despesa", cascade="all, delete-orphan")

    @property
    def data_caixa(self) -> date:
        return self.data_pagamento or self.data

    def consumo_de(self, contador_id: int):
        return next((c for c in self.consumos if c.contador_id == contador_id), None)


grupo_fracao = db.Table(
    "grupo_fracao",
    db.Column("grupo_id", db.Integer, db.ForeignKey("grupo.id"), primary_key=True),
    db.Column("fracao_id", db.Integer, db.ForeignKey("fracao.id"), primary_key=True),
)


class Grupo(db.Model):
    """Grupo de repartição (ex.: "Garagem -1"): despesas divididas só pelas frações do grupo, por permilagem."""

    id = db.Column(db.Integer, primary_key=True)
    nome = db.Column(db.String(80), unique=True, nullable=False)
    descricao = db.Column(db.String(255))

    fracoes = db.relationship("Fracao", secondary=grupo_fracao, order_by="Fracao.codigo", backref="grupos")
    contadores = db.relationship("Contador", back_populates="grupo", cascade="all, delete-orphan",
                                 order_by="Contador.nome")
    despesas = db.relationship("Despesa", back_populates="grupo")
    fechos = db.relationship("FechoGrupo", back_populates="grupo", cascade="all, delete-orphan")


class Contador(db.Model):
    """Contador/quadro próprio de uma fração dentro de um grupo (ex.: carregador de carro elétrico)."""

    id = db.Column(db.Integer, primary_key=True)
    nome = db.Column(db.String(80), nullable=False)
    grupo_id = db.Column(db.Integer, db.ForeignKey("grupo.id"), nullable=False)
    fracao_id = db.Column(db.Integer, db.ForeignKey("fracao.id"), nullable=False)

    grupo = db.relationship("Grupo", back_populates="contadores")
    fracao = db.relationship("Fracao")
    consumos = db.relationship("ConsumoContador", back_populates="contador", cascade="all, delete-orphan")


class ConsumoContador(db.Model):
    """Consumo de um contador numa fatura: valor em euros (se a fatura o separa) ou kWh × preço médio."""

    id = db.Column(db.Integer, primary_key=True)
    despesa_id = db.Column(db.Integer, db.ForeignKey("despesa.id"), nullable=False, index=True)
    contador_id = db.Column(db.Integer, db.ForeignKey("contador.id"), nullable=False)
    kwh = db.Column(db.Numeric(12, 3))
    valor_cents = db.Column(db.Integer)

    despesa = db.relationship("Despesa", back_populates="consumos")
    contador = db.relationship("Contador", back_populates="consumos")

    __table_args__ = (db.UniqueConstraint("despesa_id", "contador_id", name="uq_consumo"),)


class FechoGrupo(db.Model):
    """Fecho anual de um grupo: gera as quotas de acerto de cada fração."""

    id = db.Column(db.Integer, primary_key=True)
    grupo_id = db.Column(db.Integer, db.ForeignKey("grupo.id"), nullable=False)
    ano = db.Column(db.Integer, nullable=False)
    criado_em = db.Column(db.DateTime, nullable=False, default=_agora)

    grupo = db.relationship("Grupo", back_populates="fechos")
    quotas = db.relationship("Quota", back_populates="fecho")

    __table_args__ = (db.UniqueConstraint("grupo_id", "ano", name="uq_fecho"),)


class Aviso(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    titulo = db.Column(db.String(160), nullable=False)
    corpo = db.Column(db.Text, nullable=False)
    criado_em = db.Column(db.DateTime, nullable=False, default=_agora)
    fixado = db.Column(db.Boolean, nullable=False, default=False)
    autor_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    autor = db.relationship("User")


class Ocorrencia(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    titulo = db.Column(db.String(160), nullable=False)
    descricao = db.Column(db.Text, nullable=False)
    estado = db.Column(db.String(20), nullable=False, default="aberta")
    resposta = db.Column(db.Text)
    criado_em = db.Column(db.DateTime, nullable=False, default=_agora)
    autor_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    autor = db.relationship("User")


class Condominio(db.Model):
    """Configuração do condomínio (linha única, id=1)."""

    id = db.Column(db.Integer, primary_key=True)
    nome = db.Column(db.String(160), nullable=False, default="Condomínio")
    morada = db.Column(db.String(255))
    nif = db.Column(db.String(20))
    iban = db.Column(db.String(40))
    orcamento_anual_cents = db.Column(db.Integer, nullable=False, default=0)
    fundo_reserva_pct = db.Column(db.Integer, nullable=False, default=10)  # mínimo legal: 10%
    dia_vencimento = db.Column(db.Integer, nullable=False, default=8)
    saldo_inicial_cents = db.Column(db.Integer, nullable=False, default=0)

    @staticmethod
    def get() -> "Condominio":
        c = db.session.get(Condominio, 1)
        if c is None:
            c = Condominio(id=1)
            db.session.add(c)
            db.session.commit()
        return c
