"""Sincronización automática (webhook en tiempo real + respaldo periódico) de notas
nativas de Opportunities en Close CRM hacia el campo personalizado `Notes`
para que siempre aparezcan actualizadas en Opportunities List.
"""
import hashlib
import hmac
import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests

from connectors import close_crm

NOTES_CUSTOM_FIELD_ID = (
    os.getenv("CLOSE_NOTES_CUSTOM_FIELD_ID")
    or "cf_51gwWLdaRLUgIlTmpTTcwSdg1fgoe9Bg6HtA4pgRF7n"
).strip()
NOTES_CUSTOM_FIELD_KEY = f"custom.{NOTES_CUSTOM_FIELD_ID}"
WEBHOOK_PATH = "/webhooks/close/opportunity-notes"


def _get_session():
    key = close_crm.get_api_key()
    if not key:
        return None
    s = requests.Session()
    s.auth = (key, "")
    return s


def get_webhook_token():
    """Token determinístico para autenticar el webhook de Close sin requerir env vars extra."""
    explicit = (os.getenv("CLOSE_WEBHOOK_TOKEN") or "").strip()
    if explicit:
        return explicit
    key = close_crm.get_api_key()
    if not key:
        return ""
    return hashlib.sha256(f"close-opp-notes-sync:{key}".encode("utf-8")).hexdigest()[:32]


def verify_webhook_token(provided_token):
    expected = get_webhook_token()
    if not expected or not provided_token:
        return False
    return hmac.compare_digest(str(provided_token).strip(), expected)


def _norm_note(value):
    return (value or "").strip()


def sync_single_opportunity_note(opp_id, event_data=None):
    """Sincroniza una sola oportunidad (idempotente, sin bucles infinitos de webhook)."""
    if not opp_id or not str(opp_id).startswith("oppo_"):
        return {"status": "ignored", "reason": "invalid_opp_id"}

    # Corte rápido anti-bucle si el payload del evento ya trae ambos campos iguales
    if isinstance(event_data, dict) and "note" in event_data and NOTES_CUSTOM_FIELD_KEY in event_data:
        if _norm_note(event_data.get("note")) == _norm_note(event_data.get(NOTES_CUSTOM_FIELD_KEY)):
            return {"status": "already_in_sync", "opp_id": opp_id}

    session = _get_session()
    if not session:
        return {"status": "skipped", "reason": "no_close_api_key"}

    url = f"{close_crm.BASE_URL}/opportunity/{opp_id}/"
    r = session.get(url, timeout=15)
    if r.status_code == 404:
        return {"status": "not_found", "opp_id": opp_id}
    r.raise_for_status()
    opp = r.json()

    native_note = _norm_note(opp.get("note"))
    custom_note = _norm_note(opp.get(NOTES_CUSTOM_FIELD_KEY))

    if native_note == custom_note:
        return {"status": "already_in_sync", "opp_id": opp_id}

    new_val = native_note if native_note else None
    put_res = session.put(url, json={NOTES_CUSTOM_FIELD_KEY: new_val}, timeout=15)
    put_res.raise_for_status()
    return {"status": "synced", "opp_id": opp_id}


def sync_all_opportunity_notes():
    """Barrido completo de respaldo: alinea todas las oportunidades desfasadas en Close CRM."""
    session = _get_session()
    if not session:
        return "Close Notes: CLOSE_CRM_API_KEY no configurada"

    skip = 0
    total_checked = 0
    to_update = []

    while True:
        r = session.get(
            f"{close_crm.BASE_URL}/opportunity/?_limit=100&_skip={skip}",
            timeout=20,
        )
        r.raise_for_status()
        data = r.json()
        opps = data.get("data", [])
        if not opps:
            break

        for opp in opps:
            total_checked += 1
            native_note = _norm_note(opp.get("note"))
            custom_note = _norm_note(opp.get(NOTES_CUSTOM_FIELD_KEY))
            if native_note != custom_note:
                to_update.append((opp["id"], native_note if native_note else None))

        if not data.get("has_more"):
            break
        skip += 100

    if not to_update:
        return f"Close Notes: {total_checked} revisadas, todas al día"

    def _put_one(opp_id, val):
        for attempt in range(3):
            try:
                resp = session.put(
                    f"{close_crm.BASE_URL}/opportunity/{opp_id}/",
                    json={NOTES_CUSTOM_FIELD_KEY: val},
                    timeout=15,
                )
                if resp.status_code == 200:
                    return True
                if resp.status_code == 429:
                    time.sleep(float(resp.headers.get("Retry-After", 2)))
                    continue
                return False
            except Exception:
                if attempt == 2:
                    return False
                time.sleep(1)
        return False

    synced = 0
    errors = 0
    with ThreadPoolExecutor(max_workers=4) as ex:
        futures = [ex.submit(_put_one, oid, val) for oid, val in to_update]
        for fut in as_completed(futures):
            if fut.result():
                synced += 1
            else:
                errors += 1

    if errors:
        return f"Close Notes: {total_checked} revisadas, {synced} sincronizadas, {errors} errores"
    return f"Close Notes: {total_checked} revisadas, {synced} sincronizadas"


def ensure_close_webhook_registered():
    """Asegura que exista un webhook activo en Close CRM apuntando a la URL pública de Render."""
    base_url = (
        os.getenv("PUBLIC_BASE_URL")
        or os.getenv("RENDER_EXTERNAL_URL")
        or ""
    ).strip().rstrip("/")

    if not base_url.startswith("https://"):
        return "Webhook Close: omitido (entorno sin URL pública HTTPS)"

    session = _get_session()
    if not session:
        return "Webhook Close: omitido (sin CLOSE_CRM_API_KEY)"

    token = get_webhook_token()
    target_url = f"{base_url}{WEBHOOK_PATH}?token={token}"

    res = session.get(f"{close_crm.BASE_URL}/webhook/", timeout=15)
    res.raise_for_status()
    webhooks = res.json().get("data", [])

    matching = [w for w in webhooks if WEBHOOK_PATH in (w.get("url") or "")]
    for w in matching:
        if w.get("url") == target_url:
            if w.get("status") != "active":
                session.put(
                    f"{close_crm.BASE_URL}/webhook/{w['id']}/",
                    json={"status": "active"},
                    timeout=15,
                )
                return f"Webhook Close reactivado ({w['id']})"
            return f"Webhook Close activo ({w['id']})"
        else:
            # Limpiar suscripción vieja del mismo path antes de crear la actualizada
            try:
                session.delete(f"{close_crm.BASE_URL}/webhook/{w['id']}/", timeout=15)
            except Exception:
                pass

    payload = {
        "url": target_url,
        "verify_ssl": True,
        "events": [
            {"object_type": "opportunity", "action": "created"},
            {"object_type": "opportunity", "action": "updated"},
        ],
    }
    create_res = session.post(f"{close_crm.BASE_URL}/webhook/", json=payload, timeout=15)
    create_res.raise_for_status()
    wid = create_res.json().get("id")
    return f"Webhook Close registrado ({wid} -> {base_url}{WEBHOOK_PATH})"
