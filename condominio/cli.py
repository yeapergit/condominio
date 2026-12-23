"""Comandos: `flask --app wsgi criar-admin` e `flask --app wsgi dados-exemplo`."""
import random
from datetime import date, timedelta

import click

from . import finance
from decimal import Decimal

from .models import (ROLE_ADMIN, Aviso, Condominio, ConsumoContador, Contador, Despesa, Fracao, Grupo,
                     Ocorrencia, Pagamento, Quota, User, db)


def register_cli(app):
    @app.cli.command("criar-admin")
    @click.option("--nome", prompt=True)
    @click.option("--email", prompt=True)
    @click.password_option()
    def criar_admin(nome, email, password):
        """Cria um utilizador administrador."""
        if User.query.filter_by(email=email.lower()).first():
            raise click.ClickException("Já existe um utilizador com esse email.")
        u = User(nome=nome, email=email.lower(), role=ROLE_ADMIN)
        u.set_password(password)
        db.session.add(u)
        db.session.commit()
        click.echo(f"Administrador {email} criado.")

    @app.cli.command("dados-exemplo")
    @click.option("--reset", is_flag=True, help="Apaga todos os dados antes (as tabelas mantêm-se).")
    def dados_exemplo(reset):
        """Preenche a base de dados com dados fictícios para experimentar. Correr `flask db upgrade` antes."""
        if reset:
            for table in reversed(db.metadata.sorted_tables):
                db.session.execute(table.delete())
            db.session.commit()
        if User.query.first():
            raise click.ClickException("A base de dados já tem dados. Use --reset para recomeçar.")
        seed_demo()
        click.echo("Dados de exemplo criados. Admin: admin@exemplo.pt / demo1234 · "
                   "Condómino: ana@exemplo.pt / demo1234")


def seed_demo(hoje: date | None = None) -> None:
    """Dados 100% fictícios."""
    rnd = random.Random(42)
    hoje = hoje or date.today()

    cond = Condominio.get()
    cond.nome = "Edifício Jacarandá"
    cond.morada = "Rua das Flores, 123, 4000-000 Porto"
    cond.nif = "900000000"
    cond.iban = "PT50 0000 0000 0000 0000 0000 0"
    cond.orcamento_anual_cents = 2_160_000  # 21 600 €
    cond.fundo_reserva_pct = 10
    cond.dia_vencimento = 8
    cond.saldo_inicial_cents = 350_000

    admin = User(nome="Administração", email="admin@exemplo.pt", role=ROLE_ADMIN)
    admin.set_password("demo1234")
    db.session.add(admin)

    nomes = ["Ana Silva", "Bruno Costa", "Carla Sousa", "Diogo Martins", "Eva Rocha", "Filipe Lopes",
             "Gabriela Nunes", "Hugo Pereira", "Inês Ferreira", "João Almeida"]
    andares = ["R/C Esq.", "R/C Dto.", "1.º Esq.", "1.º Dto.", "2.º Esq.", "2.º Dto.",
               "3.º Esq.", "3.º Dto.", "4.º Esq.", "4.º Dto."]
    perms = [95, 95, 100, 100, 100, 100, 100, 100, 105, 105]
    users = []
    for i, nome in enumerate(nomes):
        email = ("ana" if i == 0 else nome.split()[0].lower().replace("ê", "e").replace("é", "e")) + "@exemplo.pt"
        u = User(nome=nome, email=email, telefone=f"91{i:07d}")
        u.set_password("demo1234")
        db.session.add(u)
        users.append(u)
    db.session.flush()
    fracoes = []
    for i, (and_, perm) in enumerate(zip(andares, perms, strict=True)):
        f = Fracao(codigo=chr(65 + i), designacao=and_, permilagem=perm, proprietario_id=users[i].id)
        db.session.add(f)
        fracoes.append(f)
    db.session.commit()

    # 12 meses de quotas
    for p in finance.ultimos_periodos(12, hoje):
        finance.emitir_quotas_mensais(p)
    finance.emitir_quota_extra("Pintura da fachada (1.ª prestação)", 300_000,
                               finance.vencimento_para(finance.ultimos_periodos(4, hoje)[0], 15))
    # próximo mês (ainda não vencido)
    nxt = date(hoje.year + (hoje.month == 12), hoje.month % 12 + 1, 1)
    finance.emitir_quotas_mensais(nxt.strftime("%Y-%m"))

    # pagamentos: maioria em dia, alguns atrasados
    comportamento = {"A": 1.0, "B": 1.0, "C": 0.75, "D": 1.0, "E": 0.5, "F": 1.0,
                     "G": 1.0, "H": 0.9, "I": 1.0, "J": 0.0}
    metodos = ["transferencia", "transferencia", "mbway", "multibanco"]
    for f in fracoes:
        taxa = comportamento[f.codigo]
        por_periodo = {}
        for q in Quota.query.filter(Quota.fracao_id == f.id, Quota.vencimento <= hoje).all():
            por_periodo.setdefault(q.vencimento, 0)
            por_periodo[q.vencimento] += q.valor_cents
        vencs = sorted(por_periodo)
        n_pagos = round(len(vencs) * taxa)
        for v in vencs[:n_pagos]:
            d = min(v - timedelta(days=rnd.randint(0, 6)), hoje)
            db.session.add(Pagamento(fracao_id=f.id, data=d, valor_cents=por_periodo[v],
                                     metodo=rnd.choice(metodos), referencia=f"REF{rnd.randint(10000, 99999)}"))
    db.session.commit()

    # despesas recorrentes + pontuais
    recorrentes = [("Limpeza", "Limpezas Brilho Lda.", "Limpeza mensal das áreas comuns", 28_000),
                   ("Eletricidade", "Fornecedor de energia", "Eletricidade áreas comuns", 9_500),
                   ("Elevador", "Elevadores Norte", "Contrato de manutenção do elevador", 14_500),
                   ("Água", "Águas Municipais", "Água das áreas comuns", 3_200),
                   ("Administração", "—", "Despesas bancárias", 900)]
    for p in finance.ultimos_periodos(12, hoje):
        y, m = map(int, p.split("-"))
        for cat, forn, desc, base in recorrentes:
            valor = int(base * rnd.uniform(0.9, 1.15))
            d = date(y, m, rnd.randint(3, 25))
            if d > hoje:
                continue
            db.session.add(Despesa(data=d, categoria=cat, fornecedor=forn, descricao=desc,
                                   valor_cents=valor, pago=(d <= hoje - timedelta(days=10))))
    pontuais = [(300, "Seguro", "Seguradora Atlântico", "Seguro multirriscos anual", 125_000),
                (200, "Manutenção", "Canalizações Silva", "Reparação de fuga na garagem", 38_500),
                (120, "Jardinagem", "Verde Vivo", "Poda das árvores", 22_000),
                (90, "Obras", "Pinturas & Fachadas", "Pintura da fachada - adjudicação", 240_000),
                (40, "Manutenção", "Eletro Porto", "Substituição de luminárias LED", 46_000),
                (15, "Outros", "Serralharia Central", "Cópia de comandos da garagem", 6_000)]
    for dias, cat, forn, desc, valor in pontuais:
        db.session.add(Despesa(data=hoje - timedelta(days=dias), categoria=cat, fornecedor=forn,
                               descricao=desc, valor_cents=valor, pago=True))

    # Garagem: um contador por piso; cada piso tem um quadro próprio de carro elétrico.
    por_codigo = {f.codigo: f for f in fracoes}
    pisos = [("Garagem -1", "Eletricidade do piso -1", ["A", "B"], "B", (280, 380)),
             ("Garagem -2", "Eletricidade do piso -2", ["C", "D", "E", "F"], "E", (480, 650))]
    for nome, desc, codigos, dono_ve, (kmin, kmax) in pisos:
        g = Grupo(nome=nome, descricao=desc, fracoes=[por_codigo[c] for c in codigos])
        db.session.add(g)
        db.session.flush()
        ve = Contador(nome="Quadro carro elétrico", grupo_id=g.id, fracao_id=por_codigo[dono_ve].id)
        db.session.add(ve)
        db.session.flush()
        for p in finance.ultimos_periodos(12, hoje):
            y, m = map(int, p.split("-"))
            d = date(y, m, 20)
            if d > hoje or y != hoje.year:
                continue
            kwh = Decimal(rnd.randint(kmin, kmax))
            valor = int(kwh * Decimal("22.5")) + 850  # ~0,225 €/kWh + termo fixo
            db.session.add(Despesa(data=d, categoria="Eletricidade", fornecedor="Fornecedor de energia",
                                   descricao=f"Eletricidade {nome}", valor_cents=valor, pago=True,
                                   grupo_id=g.id, kwh_total=kwh,
                                   consumos=[ConsumoContador(contador_id=ve.id, kwh=Decimal(rnd.randint(90, 180)))]))
    # Um condómino com acesso por link pessoal (o link pode ser gerado de novo no painel).
    users[1].definir_acesso_por_link()

    db.session.add(Aviso(titulo="Assembleia geral ordinária",
                         corpo="Convocam-se todos os condóminos para a assembleia geral ordinária, "
                               "no hall de entrada, às 21h00. Ordem de trabalhos: aprovação de contas "
                               "e orçamento para o próximo ano.",
                         fixado=True, autor_id=admin.id))
    db.session.add(Aviso(titulo="Limpeza da garagem",
                         corpo="Na próxima terça-feira será feita a lavagem da garagem. "
                               "Por favor retirem as viaturas até às 9h00.", autor_id=admin.id))
    db.session.add(Ocorrencia(titulo="Lâmpada fundida no 2.º andar",
                              descricao="A lâmpada do patamar do 2.º andar não acende.",
                              autor_id=users[0].id))
    db.session.add(Ocorrencia(titulo="Porta da garagem lenta", descricao="O portão demora muito a abrir.",
                              estado="em_curso", resposta="Técnico agendado para esta semana.",
                              autor_id=users[3].id))
    db.session.commit()
