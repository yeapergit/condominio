# Deploy no Azure App Service (plano gratuito F1)

O plano **F1 é gratuito**. A pasta `/home` é persistente, por isso a base de dados SQLite fica guardada entre reinícios e deploys sem pagar uma base de dados à parte.

**Limites do F1:**
- 60 minutos de CPU por dia e 1 GB de RAM, que chegam para um condomínio
- A app "adormece" ao fim de cerca de 20 minutos sem visitas, e o primeiro acesso a seguir demora uns segundos
- O endereço é `https://<nome>.azurewebsites.net`, com HTTPS incluído
- Domínio próprio com HTTPS só nos planos pagos

> Para criar a conta Azure gratuita, a Microsoft pede um cartão só para verificar a identidade. O plano F1 não cobra nada.

O deploy é automático a partir do GitHub Actions (`.github/workflows/ci-cd.yml`). O GitHub entra no Azure por **OIDC**, por isso não fica guardada nenhuma palavra-passe nem chave de longa duração, e a identidade usada só tem permissão sobre esta app (papel *Website Contributor*).

---

## 1. Pré-requisitos (uma vez)

```powershell
winget install -e --id Microsoft.AzureCLI
```

```powershell
az login
```

## 2. Criar a app

Altere `$APP` para um nome único no mundo (passa a fazer parte do endereço).

```powershell
$RG = "rg-condominio"; $PLAN = "plan-condominio"; $APP = "condominio-SEU-NOME"; $LOC = "westeurope"
```

```powershell
az group create -n $RG -l $LOC
```

```powershell
az appservice plan create -g $RG -n $PLAN --is-linux --sku F1
```

```powershell
az webapp create -g $RG -p $PLAN -n $APP --runtime "PYTHON:3.12"
```

Configuração da app. A `SECRET_KEY` é gerada aqui e guardada só no Azure:

```powershell
$SECRET = python -c "import secrets; print(secrets.token_hex(32))"
```

```powershell
az webapp config appsettings set -g $RG -n $APP --settings SECRET_KEY=$SECRET DATABASE_URL="sqlite:////home/data/condominio.db" SESSION_COOKIE_SECURE=1 TRUST_PROXY=1 SCM_DO_BUILD_DURING_DEPLOYMENT=true WEBSITES_ENABLE_APP_SERVICE_STORAGE=true
```

```powershell
az webapp config set -g $RG -n $APP --startup-file "sh startup.sh" --ftps-state Disabled --min-tls-version 1.2
```

```powershell
az webapp update -g $RG -n $APP --https-only true
```

## 3. Dar ao GitHub permissão de deploy (OIDC)

```powershell
$APP_ID = az ad app create --display-name "github-deploy-$APP" --query appId -o tsv
```

```powershell
az ad sp create --id $APP_ID
```

Credencial federada: só o environment `production` do repositório `yeapergit/condominio` pode usar esta identidade.

```powershell
@{ name = "github-production"; issuer = "https://token.actions.githubusercontent.com"; subject = "repo:yeapergit/condominio:environment:production"; audiences = @("api://AzureADTokenExchange") } | ConvertTo-Json | Set-Content fed.json
```

```powershell
az ad app federated-credential create --id $APP_ID --parameters fed.json; Remove-Item fed.json
```

Permissão limitada a esta app (e não à subscrição toda):

```powershell
$SCOPE = az webapp show -g $RG -n $APP --query id -o tsv
```

```powershell
az role assignment create --assignee $APP_ID --role "Website Contributor" --scope $SCOPE
```

Valores para o GitHub:

```powershell
"AZURE_CLIENT_ID=$APP_ID"; "AZURE_TENANT_ID=$(az account show --query tenantId -o tsv)"; "AZURE_SUBSCRIPTION_ID=$(az account show --query id -o tsv)"; "AZURE_WEBAPP_NAME=$APP"
```

## 4. Configurar o GitHub

No repositório: **Settings → Secrets and variables → Actions**
- Separador **Secrets**: `AZURE_CLIENT_ID`, `AZURE_TENANT_ID` e `AZURE_SUBSCRIPTION_ID`
- Separador **Variables**: `AZURE_WEBAPP_NAME`

Recomendado: em **Settings → Environments → production**, adicionar-se como *Required reviewer*. Assim cada deploy espera pela sua aprovação.

Enquanto a variável `AZURE_WEBAPP_NAME` não existir, o pipeline só corre os testes e o job de deploy é ignorado.

## 5. Primeiro deploy e administrador

Faça push para o `main`, ou corra o workflow manualmente em **Actions → CI/CD → Run workflow**. No fim, o job verifica sozinho que `/healthz` responde.

Para criar o administrador, abra uma consola SSH na app: no portal Azure, **App Service → Development Tools → SSH**, ou com o comando abaixo.

```powershell
az webapp ssh -g $RG -n $APP
```

Já dentro da consola:

```sh
cd /home/site/wwwroot && . "$(find / -path '*antenv/bin/activate' 2>/dev/null | head -1)"
flask --app wsgi criar-admin
```

Depois entre em `https://<nome>.azurewebsites.net` e configure o condomínio.

## Cópias de segurança

A base de dados está em `/home/data/condominio.db`. Para descarregar uma cópia, use o portal (**Advanced Tools → Kudu → File manager**) ou o comando:

```powershell
az webapp ssh -g $RG -n $APP
```

e, dentro da consola, `sqlite3 /home/data/condominio.db ".backup /home/data/backup.db"`.

## Remover tudo

```powershell
az group delete -n $RG
```

```powershell
az ad app delete --id $APP_ID
```
