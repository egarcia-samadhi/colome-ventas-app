import os
from datetime import datetime, timezone

# Archivo chico, separado de la DB, que guarda el timestamp de la ultima
# llamada EXITOSA a la API de Redline -- mostrado en el header de la app
# (debajo de los datos del usuario logueado), pedido explicito de Ezequiel
# 2026-12-22 para que se note a simple vista si la sincronizacion con
# Redline esta al dia.
_SYNC_FILE = os.path.join(os.path.dirname(os.environ.get('IG_VENTAS_CACHE_DIR', '/data/ig_ventas_cache')), 'redline_last_sync.txt')


def marcar_sync_ok() -> None:
    try:
        with open(_SYNC_FILE, 'w') as f:
            f.write(datetime.now(timezone.utc).isoformat())
    except OSError:
        pass


def ultimo_sync() -> str | None:
    try:
        with open(_SYNC_FILE) as f:
            return f.read().strip()
    except FileNotFoundError:
        return None
