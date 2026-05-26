"""
env_loader.py
─────────────
Carga automáticamente variables de entorno desde un archivo .env.

Debe importarse como PRIMER import local en cualquier punto de entrada
(main.py, paper_trading.py, backtesting.py, dashboard.py) para que
config.py y market_data.py lean las variables DESPUÉS de que el .env
esté en os.environ.

Cadena de prioridad final (mayor → menor):
  1. Variables ya en el entorno  (Replit Secrets, exports de shell)
  2. .env en la raíz del proyecto (un nivel arriba de python-app/)
  3. .env en python-app/
  4. saved_config.json  (wizard del dashboard)
  5. Fallbacks hardcodeados en config.py

Con override=False las variables existentes (Replit Secrets) NUNCA
son sobreescritas — compatibilidad total con Replit Secrets.
"""

import os
import sys
from pathlib import Path

from dotenv import load_dotenv

_HERE = Path(__file__).parent   # python-app/
_ROOT = _HERE.parent            # raíz del proyecto

# Candidatos en orden (el primero con .env gana para cada clave ausente)
_candidates = [
    _ROOT / ".env",   # raíz del proyecto — ubicación recomendada
    _HERE / ".env",   # python-app/        — alternativa
]

_loaded_from: list[str] = []
for _path in _candidates:
    if _path.is_file():
        load_dotenv(dotenv_path=_path, override=False)
        _loaded_from.append(str(_path))

# ── Informe de carga ───────────────────────────────────────────────────────

if _loaded_from:
    print(f"  [env] ✅ .env cargado desde: {', '.join(_loaded_from)}", file=sys.stderr)
else:
    print(
        "  [env] ℹ  No se encontró archivo .env — "
        "usando variables de entorno existentes (Replit Secrets, etc.).",
        file=sys.stderr,
    )

# ── Diagnóstico de claves de API ── (leído DESPUÉS de load_dotenv) ────────

TWELVEDATA_API_KEY   = os.getenv("TWELVEDATA_API_KEY",   "")
ALPHAVANTAGE_API_KEY = os.getenv("ALPHAVANTAGE_API_KEY", "")

print("[DEBUG] TWELVEDATA_API_KEY loaded :", bool(TWELVEDATA_API_KEY), file=sys.stderr)
print("[DEBUG] ALPHAVANTAGE_API_KEY loaded:", bool(ALPHAVANTAGE_API_KEY), file=sys.stderr)

if not TWELVEDATA_API_KEY and not ALPHAVANTAGE_API_KEY:
    print(
        "\n"
        "╔══════════════════════════════════════════════════════════════════╗\n"
        "║  ⚠  Sin clave de datos de mercado                               ║\n"
        "║                                                                  ║\n"
        "║  Configura al menos UNA de estas en .env o Replit Secrets:      ║\n"
        "║    TWELVEDATA_API_KEY   →  https://twelvedata.com/register       ║\n"
        "║    ALPHAVANTAGE_API_KEY →  https://www.alphavantage.co           ║\n"
        "║                                                                  ║\n"
        "║  El bot usará caché en disco hasta que se configure una clave.   ║\n"
        "╚══════════════════════════════════════════════════════════════════╝\n",
        file=sys.stderr,
    )
elif not TWELVEDATA_API_KEY:
    print(
        "  [env] ℹ  TWELVEDATA_API_KEY no configurada — "
        "usando AlphaVantage como fuente primaria.",
        file=sys.stderr,
    )
