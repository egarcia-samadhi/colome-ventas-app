"""Maestro de Clientes -- endpoint server-to-server para otros proyectos
(pedido 2026-12-21: Colomé-Producción lo necesita para poblar el selector
de cliente del Simulador de Reservas; NO duplicar en ese backend la
deduplicación que ya hace acá `ig_ventas.ventas_por_cliente`).

NO lleva CUIT/razón social -- ig_ventas no trae esos campos (ver docstring
de `maestro_clientes` en ig_ventas.py: la única fuente con CUIT es
afip_comprobantes, carga manual mensual con cobertura parcial, descartada
para este maestro). Devuelve código ERP (`c_cliente`) + nombre (`n_cliente`),
el único maestro de clientes real disponible acá -- mismo universo (VINOS
**, histórico desde 2025-09-01) que "Otros Análisis -> Por Cliente".

Auth propia (`X-Internal-Token`), NO el SSO de usuarios (`sso_session`) que
usa el resto de la app -- este endpoint lo consume un backend, no una
persona logueada en el portal."""
import hmac
import os
from datetime import date

from fastapi import APIRouter, Depends, Header, HTTPException, Request

from ig_ventas import maestro_clientes

router = APIRouter(prefix="/api/clientes", tags=["clientes"])

INTERNAL_API_TOKEN = os.environ["INTERNAL_API_TOKEN"]
DESDE_HISTORICO = date(2025, 9, 1)


def require_internal_token(x_internal_token: str | None = Header(default=None)):
    if not x_internal_token or not hmac.compare_digest(x_internal_token, INTERNAL_API_TOKEN):
        raise HTTPException(status_code=401, detail="invalid or missing X-Internal-Token")


@router.get("")
async def obtener_maestro_clientes(_=Depends(require_internal_token)):
    rows = maestro_clientes(DESDE_HISTORICO, date.today())
    return [{"codigo": r["c_cliente"], "nombre": r["n_cliente"]} for r in rows]


@router.get("/maestro-sso")
async def obtener_maestro_clientes_sso(request: Request):
    """Mismo maestro de arriba, pero con el login SSO normal (admin) en vez
    de X-Internal-Token -- parche temporal del 2026-12-29: la conexión
    server-to-server con colome-produccion-app (vía X-Internal-Token) está
    caída (401, token desincronizado entre ambos servicios) y Ezequiel pidió
    traer el maestro igual para cargarlo a mano del otro lado, sin tocar el
    VPS. Sacar cuando se resuelva el token real."""
    from app import get_sso_session
    session = get_sso_session(request)
    if not session or session.get("role") != "admin":
        raise HTTPException(status_code=403, detail="admin only")
    rows = maestro_clientes(DESDE_HISTORICO, date.today())
    return [{"codigo": r["c_cliente"], "nombre": r["n_cliente"]} for r in rows]
