#!/bin/sh
# Arranque em produção (Azure App Service / Docker): aplica migrações e inicia o gunicorn.
# 1 worker porque a base de dados é SQLite e o limite de tentativas de login fica em memória.
set -e
flask --app wsgi db upgrade
exec gunicorn --bind "0.0.0.0:${PORT:-8000}" --workers 1 --threads 4 --timeout 120 --access-logfile - wsgi:app
