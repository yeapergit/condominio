# Gestão de Condomínio

Web app responsive (desktop e telemóvel) para gerir um condomínio: quotas, pagamentos, despesas, avisos e ocorrências, com um painel para a administração e uma área para cada condómino.

Feita com **Flask + SQLite + Bootstrap 5 + Chart.js**. Não tem build de frontend nem dependências pesadas.

## Funcionalidades

**Administração**
- Dashboard com saldo em caixa, total em dívida, recebido e despesas do ano, taxa de cobrança, gráfico de recebido vs despesas (12 meses), evolução do saldo, despesas por categoria e lista de devedores com antiguidade da dívida (+30/+90 dias)
- Frações com permilagem e condómino associado; conta corrente de cada fração
- Emissão de quotas mensais (orçamento anual ÷ 12, repartido por permilagem, mais o fundo comum de reserva) e de quotas extraordinárias. A repartição bate certo ao cêntimo
- Registo de pagamentos (transferência, MB WAY, Multibanco, numerário, cheque)
- Despesas por categoria e fornecedor, pagas ou por pagar
- **Garagem e outros grupos de repartição**: despesas pagas pela caixa ao longo do ano e cobradas só às frações do grupo, por permilagem, num acerto anual. Os contadores próprios (ex.: carregador de carro elétrico) são cobrados só à fração dona e descontados ao total da fatura, em euros ou em kWh × preço médio. Mostra a previsão do que cada fração vai pagar no fim do ano
- Gestão de condóminos e administradores, com dois tipos de acesso: email + palavra-passe, ou **link pessoal** (link único e QR code para enviar por WhatsApp; o condómino entra sem palavra-passe; pode ser revogado ou gerado de novo)
- Avisos (podem ser fixados no topo) e gestão de ocorrências reportadas pelos condóminos
- Exportação para CSV (devedores e despesas)
- Configuração: orçamento anual, % do fundo de reserva, dia de vencimento, IBAN, saldo inicial

**Condómino**
- A sua situação (em dia, em dívida ou com crédito), a próxima quota e o IBAN para pagar
- Previsão do que vai pagar de garagem no acerto anual, incluindo o seu contador próprio
- Conta corrente com todos os movimentos e o saldo acumulado
- Despesas do condomínio, para transparência
- Avisos
- Reportar ocorrências e ver a resposta da administração

Tem também modo claro/escuro, e no telemóvel as tabelas passam a ser mostradas como cartões.

## Correr localmente

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements-dev.txt
flask --app wsgi db upgrade         # cria/atualiza as tabelas (migrações)
flask --app wsgi dados-exemplo      # dados fictícios para experimentar
flask --app wsgi run
```

Abrir http://127.0.0.1:5000. As contas de demonstração são `admin@exemplo.pt` e `ana@exemplo.pt`, ambas com a palavra-passe `demo1234`.

Para começar com dados reais, sem os de exemplo:

```powershell
flask --app wsgi criar-admin
```

Depois, em **Configuração**, defina o orçamento, crie as **Frações** e os **Condóminos** e emita as quotas em **Quotas → Emitir mês**.

> No Windows, se a pasta do projeto tiver um caminho muito longo, o SQLAlchemy pode falhar com "The filename or extension is too long". Crie o venv num caminho curto (ex.: `C:\venvs\condo`).

## Alterar o modelo de dados

Depois de mudar `condominio/models.py`:

```powershell
flask --app wsgi db migrate -m "descrição da alteração"
```

Reveja o ficheiro gerado em `migrations/versions/` e faça commit. Em produção, as migrações são aplicadas sozinhas no arranque (`startup.sh`). Há um teste que falha se faltar gerar uma migração.

## Testes e qualidade

```powershell
pytest --cov
```

```powershell
ruff check .
```

São cerca de 310 testes, organizados por área:

| Ficheiro | O que cobre |
|---|---|
| `test_money.py` | Funções puras: conversão e formatação de euros, datas, repartição por permilagem ao cêntimo |
| `test_finance.py` | Caixa, saldos por fração (FIFO), conta corrente, emissão de quotas, taxa de cobrança |
| `test_auth.py` | Login, sessões, mudança de palavra-passe, limite de tentativas, CSRF, redirecionamentos |
| `test_permissions.py` | O que cada perfil pode ver e fazer (anónimo, condómino, admin) |
| `test_admin.py` | Fluxos e validações do painel de administração |
| `test_resident.py` | Área do condómino, isolamento entre condóminos, XSS |
| `test_grupos.py` | Garagem: repartição por permilagem, contadores em € e kWh, previsão, fecho anual e bloqueios |
| `test_link.py` | Acesso por link pessoal: criação, entrada, revogação, novo link, mudança de tipo de acesso |
| `test_app.py` | Cabeçalhos de segurança (CSP), erros, CLI, migrações |

A cobertura mínima exigida é 90% (está em cerca de 97%).

## CI/CD

O ficheiro `.github/workflows/ci-cd.yml` faz o seguinte:
- **Em cada push e pull request:** lint (ruff, com regras de segurança), testes com cobertura em Python 3.12 e 3.13, e verificação de que as migrações se aplicam numa base de dados vazia.
- **Em push para o `main`, se os testes passarem:** deploy automático para o Azure App Service, seguido de uma verificação de que a app responde em `/healthz`.

O deploy só fica ativo depois de configurar o Azure. Ver [docs/DEPLOY-AZURE.md](docs/DEPLOY-AZURE.md).

## Configuração (variáveis de ambiente)

| Variável | Descrição |
|---|---|
| `SECRET_KEY` | Chave das sessões. Se não for definida, é gerada uma e guardada em `instance/secret_key` |
| `DATABASE_URL` | Por omissão é SQLite em `instance/condominio.db`. Aceita PostgreSQL (`postgresql+psycopg://…`, requer `pip install psycopg`) |
| `SESSION_COOKIE_SECURE` | `1` em produção, com HTTPS (ativa também o HSTS) |
| `TRUST_PROXY` | `1` atrás de um proxy (Azure, Cloud Run), para obter o IP real do cliente |

## Publicar

- **Azure App Service F1 (gratuito).** É a opção recomendada, porque a SQLite persiste em `/home`. Ver [docs/DEPLOY-AZURE.md](docs/DEPLOY-AZURE.md).
- **Docker.** O `Dockerfile` guarda a base de dados no volume `/data`. Em serviços sem disco persistente, como o Cloud Run, use uma base de dados gerida através de `DATABASE_URL`.

## Segurança

- Palavras-passe guardadas com hash (scrypt) e proteção CSRF em todos os formulários
- Limite de tentativas de login (10 por minuto e 50 por hora, por IP), com tempo de resposta igual para emails existentes e inexistentes
- Mudar a palavra-passe termina as outras sessões, e desativar um utilizador corta-lhe o acesso de imediato
- Content-Security-Policy com nonce, HSTS, X-Frame-Options e cookies `HttpOnly`/`Secure`/`SameSite`
- Os condóminos só veem as suas frações e não têm acesso a dados de outros condóminos nem à lista de devedores
- O redirecionamento após login só aceita caminhos locais, e os CSV exportados vão protegidos contra injeção de fórmulas
- A palavra-passe temporária de um novo utilizador é mostrada uma só vez e não fica guardada no cookie
- Link pessoal: token aleatório de 256 bits, guardado só como hash (SHA-256). Vai no fragmento do URL (`/entrar#…`), que o browser não envia ao servidor, por isso não fica em logs nem no Referer. Tem limite de tentativas e não está disponível para administradores. Gerar um novo link ou revogá-lo termina as sessões abertas
- Pendente: recuperação da palavra-passe e login por link enviado por email (requer um serviço SMTP)
