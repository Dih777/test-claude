#!/usr/bin/env bash
# ─── CycleTrader Pro — Script de inicialização ────────────────────────────────
set -e

cd "$(dirname "$0")"

# 1. Criar .env se não existir
if [ ! -f .env ]; then
  echo "⚠  Arquivo .env não encontrado. Criando a partir do .env.example..."
  cp .env.example .env
  echo "📝  Edite o arquivo .env e adicione suas chaves da Binance antes de continuar."
  echo "    Após editar, execute novamente: ./start.sh"
  exit 1
fi

# 2. Criar venv se não existir
if [ ! -d .venv ]; then
  echo "📦  Criando ambiente virtual Python..."
  python3 -m venv .venv
fi

# 3. Ativar venv
source .venv/bin/activate

# 4. Instalar dependências
echo "📥  Verificando dependências..."
pip install -q -r requirements.txt

# 5. Iniciar servidor
echo ""
echo "═══════════════════════════════════════════════════════"
echo "  CycleTrader Pro — Backend"
echo "  Dashboard:  http://localhost:8000"
echo "  API Docs:   http://localhost:8000/docs"
echo "  Para parar: Ctrl+C"
echo "═══════════════════════════════════════════════════════"
echo ""

python main.py
