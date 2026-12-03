"""Política de gasto externo: 0 USD por defecto y ningún host remoto implícito.

El modo local gratuito es el valor por defecto del proyecto. Este módulo
clasifica el endpoint configurado, lee el presupuesto externo y registra cada
autorización remota para poder auditar qué salió del equipo.

No hay proveedores de pago conectados: un endpoint remoto se trata como costo
**desconocido**, nunca como cero, y solo se usa con autorización explícita y
presupuesto mayor que cero.
"""

from __future__ import annotations

import ipaddress
import json
import math
import os
import tempfile
import time
from pathlib import Path
from urllib.parse import urlparse

from app.utils import utils

DEFAULT_BUDGET_USD = 0.0
LOCAL_ONLY = "local"
REMOTE = "remote"
UNKNOWN = "unknown"

_LOCAL_HOSTNAMES = {"localhost", "localhost.localdomain", "::1"}


class CostPolicyError(ValueError):
    """Endpoint remoto sin autorización o presupuesto insuficiente."""


def classify_endpoint(url: str | None) -> str:
    """Clasifica un endpoint como ``local``, ``remote`` o ``unknown``.

    Solo se aceptan como locales el loopback, rangos privados y enlace local.
    Cualquier otro host con nombre se clasifica como remoto: si no se puede
    probar que es local, exige autorización. ``unknown`` queda reservado para
    valores sin host utilizable, que también se rechazan.
    """
    value = str(url or "").strip()
    if not value:
        return UNKNOWN
    try:
        host = urlparse(value).hostname
    except ValueError:
        return UNKNOWN
    if not host:
        return UNKNOWN
    host = host.lower().rstrip(".")
    if host in _LOCAL_HOSTNAMES:
        return LOCAL_ONLY
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        # Un nombre de host no verificable nunca se asume local.
        return REMOTE
    if address.is_loopback or address.is_private or address.is_link_local:
        return LOCAL_ONLY
    return REMOTE


def cost_for(classification: str) -> dict:
    """Costo local confirmado en 0; remoto siempre desconocido."""
    if classification == LOCAL_ONLY:
        return {"kind": "local", "estimated_usd": 0.0, "confirmed_usd": 0.0}
    return {"kind": "remote", "estimated_usd": None, "confirmed_usd": None}


def external_budget_usd(app_config: dict | None = None) -> float:
    """Lee ``[app] external_budget_usd``; un valor inválido bloquea el gasto."""
    if app_config is None:
        from app.config import config

        app_config = config.app
    raw = app_config.get("external_budget_usd", DEFAULT_BUDGET_USD)
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise CostPolicyError(
            "external_budget_usd debe ser un número (0 bloquea todo gasto externo)"
        ) from exc
    if not math.isfinite(value) or value < 0:
        raise CostPolicyError(
            "external_budget_usd debe ser un número finito mayor o igual a 0"
        )
    return value


def authorization_log_path() -> Path:
    return Path(utils.storage_dir("cost", create=True)) / "remote-authorizations.jsonl"


def require_remote_authorization(
    kind: str,
    endpoint: str,
    *,
    authorized: bool,
    app_config: dict | None = None,
    log_path: str | Path | None = None,
) -> dict:
    """Devuelve el registro de la operación o falla antes de tocar la red.

    Los endpoints locales pasan siempre y no dejan registro. Un endpoint remoto
    exige ``authorized=True`` y un presupuesto externo mayor que cero; entonces
    se anota en el log para auditoría.
    """
    classification = classify_endpoint(endpoint)
    if classification == LOCAL_ONLY:
        return {
            "kind": kind,
            "endpoint": endpoint,
            "classification": classification,
            "authorized": False,
            "cost": cost_for(classification),
        }
    if classification == UNKNOWN:
        raise CostPolicyError(
            "No se pudo clasificar el endpoint de imágenes. Configura una URL "
            "http(s) con host explícito (por ejemplo http://127.0.0.1:7861/v1)."
        )
    if not authorized:
        raise CostPolicyError(
            "El endpoint de imágenes es remoto y el modo local gratuito está "
            "activo. Autorízalo explícitamente para este proyecto antes de "
            "generar frames; el costo real es desconocido."
        )
    budget = external_budget_usd(app_config)
    if budget <= 0:
        raise CostPolicyError(
            "El presupuesto externo es 0 USD, así que no se permite ningún "
            "endpoint remoto. Sube external_budget_usd solo si aceptas el gasto."
        )
    record = {
        "kind": kind,
        "endpoint": endpoint,
        "classification": classification,
        "authorized": True,
        "budget_usd": budget,
        "cost": cost_for(classification),
        "at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    _append_record(log_path or authorization_log_path(), record)
    return record


def _append_record(path: str | Path, record: dict) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n"
    fd, name = tempfile.mkstemp(prefix=".cost-", dir=path.parent)
    try:
        with os.fdopen(fd, "a", encoding="utf-8", newline="\n") as handle:
            if path.is_file():
                handle.write(path.read_text(encoding="utf-8"))
            handle.write(line)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)
