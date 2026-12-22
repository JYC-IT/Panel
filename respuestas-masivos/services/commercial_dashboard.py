"""Servicio para el Panel Comercial de Hernán (KPIs Diarios, KPs, Llamadas, Metas, Horarios y Pipelines).
Procesa en tiempo real desde Close CRM todas las métricas de desempeño de los comerciales autorizados.
"""
import json
import os
import requests
import time
from datetime import datetime, date, timedelta, timezone, time as dt_time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dotenv import load_dotenv

root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
load_dotenv(os.path.join(root_dir, ".env"), override=True)

import db
from connectors import close_crm
from services import ai_verifier

BASE_URL = close_crm.BASE_URL
KP_OUTCOME_ID = close_crm.KP_OUTCOME_ID
KP_METRIC_KEY = close_crm.KP_METRIC_KEY

# IDs de los Pipelines oficiales en Close CRM
PIPELINE_SALES_ID = "pipe_2g0VCRFwavbPI4whagZads"      # Sell
PIPELINE_PURCHASE_ID = "pipe_3BxoKZTZl7XgFpE3YpVQJr"   # Purchase

# Metas Diarias Oficiales fijadas por Hernán
DAILY_GOAL_CALLS = 120         # Mínimo 120 llamadas diarias
DAILY_GOAL_TOTAL_KPS = 15      # Mínimo 15 KPs diarios
DAILY_GOAL_CALL_KPS = 8        # La mitad de esos KPs deben ser llamadas (mínimo 50% -> 8)
DAILY_GOAL_OPPS = 5            # Mínimo 5 Oportunidades diarias

# Asesores comerciales de medio tiempo (sus metas diarias y de período son el 50%)
PART_TIME_USER_IDS = {
    "user_Q5jZI0JEzMBhQ5jnPYGP3L26rEZkMV5plxlsQBlzloc",  # Juliana Perez
}

# Todos los asesores comerciales activos visibles para Administrador
COMMERCIAL_TEAM = [
    {"id": "user_TcBTZtqa1UlOlFQyDlhLJzEywClWo3CTQwXt2OREF2e", "name": "Hernan Bonilla", "email": "hbonilla@jycexports.com"},
    {"id": "user_QrLrTvgnGNQRS7AMKX2EuCFrZKvqgKmIUloYX1TkRQd", "name": "Mariana Polanco", "email": "mpolanco@jycexports.com"},
    {"id": "user_fFN8XRtibi7NPtCPiZSM6Z5cHmw87PYKDJ8Xg6tYv4D", "name": "Roy Jones", "email": "rjones@jycexports.com"},
    {"id": "user_7cXDrv9AKnoVTSOnXBJo2oYXmUrFRDG40sIYVhmDwHA", "name": "John Abbey", "email": "solutions@jycexports.com"},
    {"id": "user_n1y0yxmKit3rxkJlxhKZXFxEvG4y4G7C4cr4GPypUTx", "name": "Sebastian Jordan", "email": "sjordan@jycmachinery.com"},
    {"id": "user_piUkoIPqMs7i1Lm3vdc2c2pE3lPjU3cCRvrmvxMonGy", "name": "Julian Prado", "email": "jp@jycmedical.com"},
    {"id": "user_ESOupvkhojB5X4SkkJ20Nv05U2Klc0ImoRgS4Hwbwms", "name": "Juan Cordoba", "email": "jcordoba@jycexports.com"},
    {"id": "user_ULEg0N4kupqyHqCSEkuQTlNynkooy2ZaFaSvPLS92sB", "name": "Laura Herrera", "email": "manager@jycexports.com"},
    {"id": "user_Q5jZI0JEzMBhQ5jnPYGP3L26rEZkMV5plxlsQBlzloc", "name": "Juliana Perez", "email": "solution@jycmedical.com"},
]

# Equipo visible para Hernán (sus comerciales asignados)
HERNAN_TEAM_IDS = {
    "user_TcBTZtqa1UlOlFQyDlhLJzEywClWo3CTQwXt2OREF2e",  # Hernan Bonilla
    "user_QrLrTvgnGNQRS7AMKX2EuCFrZKvqgKmIUloYX1TkRQd",  # Mariana Polanco
    "user_fFN8XRtibi7NPtCPiZSM6Z5cHmw87PYKDJ8Xg6tYv4D",  # Roy Jones
    "user_7cXDrv9AKnoVTSOnXBJo2oYXmUrFRDG40sIYVhmDwHA",  # John Abbey
    "user_ULEg0N4kupqyHqCSEkuQTlNynkooy2ZaFaSvPLS92sB",  # Laura Herrera
    "user_Q5jZI0JEzMBhQ5jnPYGP3L26rEZkMV5plxlsQBlzloc",  # Juliana Perez
}

COMMERCIAL_MAP = {u["id"]: u for u in COMMERCIAL_TEAM}

# Horarios Oficiales de Trabajo y Descansos de los Comerciales (Zona Horaria Local UTC-5)
# Descansos Oficiales Excluidos Automáticamente:
# 1) Pausa Matutina & Almuerzo continuo: 11:50 AM a 1:00 PM (1h 10m sin marcación)
# 2) Pausa de la Tarde: 2:35 PM a 2:45 PM (10 minutos oficiales)
COMMERCIAL_SCHEDULES = {
    "user_TcBTZtqa1UlOlFQyDlhLJzEywClWo3CTQwXt2OREF2e": {  # Hernan Bonilla
        "name": "Hernan Bonilla",
        "default": [
            (dt_time(8, 15), dt_time(11, 50)),
            (dt_time(13, 0), dt_time(14, 35)),
            (dt_time(14, 45), dt_time(17, 15))
        ],
        "schedule_label": "8:15 AM - 5:15 PM (Alm: 11:50-1:00 | Pausa: 2:35-2:45)"
    },
    "user_QrLrTvgnGNQRS7AMKX2EuCFrZKvqgKmIUloYX1TkRQd": {  # Mariana Polanco
        "name": "Mariana Polanco",
        "default": [
            (dt_time(7, 30), dt_time(11, 50)),
            (dt_time(13, 0), dt_time(14, 35)),
            (dt_time(14, 45), dt_time(17, 30))
        ],
        "monday": [
            (dt_time(8, 0), dt_time(11, 50)),
            (dt_time(13, 0), dt_time(14, 35)),
            (dt_time(14, 45), dt_time(15, 0))
        ],
        "schedule_label": "Mar-Vie: 7:30 - 5:30 (Lun: 8 - 3)"
    },
    "user_fFN8XRtibi7NPtCPiZSM6Z5cHmw87PYKDJ8Xg6tYv4D": {  # Roy Jones
        "name": "Roy Jones",
        "default": [
            (dt_time(8, 0), dt_time(11, 50)),
            (dt_time(13, 0), dt_time(14, 35)),
            (dt_time(14, 45), dt_time(17, 30))
        ],
        "schedule_label": "8:00 AM - 5:30 PM (Alm: 11:50-1:00 | Pausa: 2:35-2:45)"
    },
    "user_7cXDrv9AKnoVTSOnXBJo2oYXmUrFRDG40sIYVhmDwHA": {  # John Abbey
        "name": "John Abbey",
        "default": [
            (dt_time(8, 0), dt_time(11, 50)),
            (dt_time(13, 0), dt_time(14, 35)),
            (dt_time(14, 45), dt_time(17, 0))
        ],
        "schedule_label": "8:00 AM - 5:00 PM (Alm: 11:50-1:00 | Pausa: 2:35-2:45)"
    },
    "user_n1y0yxmKit3rxkJlxhKZXFxEvG4y4G7C4cr4GPypUTx": {  # Sebastian Jordan
        "name": "Sebastian Jordan",
        "default": [
            (dt_time(8, 0), dt_time(11, 50)),
            (dt_time(13, 0), dt_time(14, 35)),
            (dt_time(14, 45), dt_time(17, 0))
        ],
        "schedule_label": "8:00 AM - 5:00 PM (Alm: 11:50-1:00 | Pausa: 2:35-2:45)"
    },
    "user_piUkoIPqMs7i1Lm3vdc2c2pE3lPjU3cCRvrmvxMonGy": {  # Julian Prado
        "name": "Julian Prado",
        "default": [
            (dt_time(8, 0), dt_time(11, 50)),
            (dt_time(13, 0), dt_time(14, 35)),
            (dt_time(14, 45), dt_time(17, 0))
        ],
        "schedule_label": "8:00 AM - 5:00 PM (Alm: 11:50-1:00 | Pausa: 2:35-2:45)"
    },
    "user_ESOupvkhojB5X4SkkJ20Nv05U2Klc0ImoRgS4Hwbwms": {  # Juan Cordoba
        "name": "Juan Cordoba",
        "default": [
            (dt_time(8, 0), dt_time(11, 50)),
            (dt_time(13, 0), dt_time(14, 35)),
            (dt_time(14, 45), dt_time(17, 0))
        ],
        "schedule_label": "8:00 AM - 5:00 PM (Alm: 11:50-1:00 | Pausa: 2:35-2:45)"
    },
    "user_ULEg0N4kupqyHqCSEkuQTlNynkooy2ZaFaSvPLS92sB": {  # Laura Herrera
        "name": "Laura Herrera",
        "default": [
            (dt_time(8, 0), dt_time(11, 50)),
            (dt_time(13, 0), dt_time(14, 35)),
            (dt_time(14, 45), dt_time(17, 0))
        ],
        "schedule_label": "8:00 AM - 5:00 PM (Alm: 11:50-1:00 | Pausa: 2:35-2:45)"
    },
    "user_Q5jZI0JEzMBhQ5jnPYGP3L26rEZkMV5plxlsQBlzloc": {  # Juliana Perez
        "name": "Juliana Perez",
        "default": [
            (dt_time(8, 0), dt_time(11, 50)),
            (dt_time(13, 0), dt_time(14, 35)),
            (dt_time(14, 45), dt_time(17, 0))
        ],
        "schedule_label": "8:00 AM - 5:00 PM (Alm: 11:50-1:00 | Pausa: 2:35-2:45)"
    },
}

_DASHBOARD_CACHE = {}
_DAY_CALLS_CACHE = {}


def clear_cache():
    """Limpia la caché de datos comerciales y llamadas diarias para forzar sincronización fresca."""
    global _DASHBOARD_CACHE, _DAY_CALLS_CACHE
    _DASHBOARD_CACHE.clear()
    _DAY_CALLS_CACHE.clear()
    try:
        with db.get_conn() as conn:
            conn.execute("DELETE FROM dashboard_cache")
    except Exception:
        pass


DEFAULT_EXCLUDED_DATES = [
    {"date": "2026-12-08", "label": "Festivo - Inmaculada Concepcion"},
]


def get_excluded_dates():
    """Retorna la lista ordenada de fechas no laborales / festivos excluidos de los promedios."""
    raw = db.get_setting("commercial_excluded_dates", "")
    if not raw:
        try:
            db.set_setting("commercial_excluded_dates", json.dumps(DEFAULT_EXCLUDED_DATES))
        except Exception:
            pass
        return list(DEFAULT_EXCLUDED_DATES)
    try:
        items = json.loads(raw)
        if isinstance(items, list):
            clean = []
            seen = set()
            for it in items:
                d_s = str(it.get("date") or "").strip()[:10]
                if d_s and d_s not in seen:
                    seen.add(d_s)
                    clean.append({"date": d_s, "label": str(it.get("label") or "Festivo / No laboral").strip()})
            clean.sort(key=lambda x: x["date"], reverse=True)
            return clean
    except Exception:
        pass
    return []


def add_excluded_date(date_str, label=""):
    """Agrega una fecha no laboral / festivo para excluirla de los promedios diarios."""
    d_s = (date_str or "").strip()[:10]
    datetime.strptime(d_s, "%Y-%m-%d")  # validar formato
    lbl = (label or "").strip() or "Festivo / No laboral"
    items = [it for it in get_excluded_dates() if it["date"] != d_s]
    items.append({"date": d_s, "label": lbl})
    items.sort(key=lambda x: x["date"], reverse=True)
    db.set_setting("commercial_excluded_dates", json.dumps(items))
    clear_cache()
    return items


def remove_excluded_date(date_str):
    """Elimina una fecha de la lista de días excluidos de los promedios."""
    d_s = (date_str or "").strip()[:10]
    items = [it for it in get_excluded_dates() if it["date"] != d_s]
    db.set_setting("commercial_excluded_dates", json.dumps(items))
    clear_cache()
    return items


def get_agent_days_off():
    """Retorna la lista ordenada de días libres marcados por comercial (sus llamadas/métricas no cuentan ese día)."""
    raw = db.get_setting("commercial_agent_days_off", "")
    if not raw:
        return []
    try:
        items = json.loads(raw)
        if isinstance(items, list):
            clean = []
            seen = set()
            for it in items:
                uid = str(it.get("user_id") or "").strip()
                d_s = str(it.get("date") or "").strip()[:10]
                if uid and d_s and (uid, d_s) not in seen and uid in COMMERCIAL_MAP:
                    seen.add((uid, d_s))
                    clean.append({
                        "user_id": uid,
                        "user_name": COMMERCIAL_MAP[uid]["name"],
                        "date": d_s,
                        "label": str(it.get("label") or "Día libre").strip(),
                    })
            clean.sort(key=lambda x: (x["date"], x["user_name"]), reverse=True)
            return clean
    except Exception:
        pass
    return []


def add_agent_day_off(user_id, date_str, label=""):
    """Marca un día libre para un comercial específico para excluir sus llamadas y métricas de ese día."""
    uid = (user_id or "").strip()
    if uid not in COMMERCIAL_MAP:
        raise ValueError("Comercial no válido")
    d_s = (date_str or "").strip()[:10]
    datetime.strptime(d_s, "%Y-%m-%d")
    lbl = (label or "").strip() or "Día libre"
    items = [it for it in get_agent_days_off() if not (it["user_id"] == uid and it["date"] == d_s)]
    items.append({
        "user_id": uid,
        "user_name": COMMERCIAL_MAP[uid]["name"],
        "date": d_s,
        "label": lbl,
    })
    items.sort(key=lambda x: (x["date"], x["user_name"]), reverse=True)
    db.set_setting("commercial_agent_days_off", json.dumps(items))
    clear_cache()
    return items


def remove_agent_day_off(user_id, date_str):
    """Quita un día libre previamente marcado para un comercial."""
    uid = (user_id or "").strip()
    d_s = (date_str or "").strip()[:10]
    items = [it for it in get_agent_days_off() if not (it["user_id"] == uid and it["date"] == d_s)]
    db.set_setting("commercial_agent_days_off", json.dumps(items))
    clear_cache()
    return items


def _get_auth():
    return close_crm._get_auth()


def calculate_business_days(start_date_str, end_date_str, excluded_dates_set=None):
    """Calcula la cantidad de días hábiles (lunes a viernes, excluyendo festivos/fechas no laborales) entre dos fechas YYYY-MM-DD."""
    try:
        d_start = datetime.strptime(start_date_str, "%Y-%m-%d").date()
        d_end = datetime.strptime(end_date_str, "%Y-%m-%d").date()
        if d_start > d_end:
            d_start, d_end = d_end, d_start

        excl = excluded_dates_set or set()
        days_count = 0
        cur = d_start
        while cur <= d_end:
            if cur.weekday() < 5 and cur.isoformat() not in excl:  # 0=Lun ... 4=Vie y no festivo
                days_count += 1
            cur += timedelta(days=1)
        return max(1, days_count)
    except Exception:
        return 1


def format_duration(seconds):
    """Convierte segundos en formato legible: 'Xh Ym' y 'HH:MM:SS'."""
    sec = int(seconds or 0)
    hours = sec // 3600
    minutes = (sec % 3600) // 60
    remaining_sec = sec % 60
    
    formatted_h_m = f"{hours}h {minutes:02d}m"
    formatted_clock = f"{hours:02d}:{minutes:02d}:{remaining_sec:02d}"
    return {
        "seconds": sec,
        "minutes": round(sec / 60.0, 1),
        "hours": round(sec / 3600.0, 2),
        "human": formatted_h_m,
        "clock": formatted_clock
    }


def get_work_ranges(uid, dt):
    """Retorna los bloques laborales activos (excluyendo pausa/almuerzo 11:50-1:00 y pausa tarde 2:35-2:45) para un asesor según el día."""
    cfg = COMMERCIAL_SCHEDULES.get(uid, {})
    if dt.weekday() == 0 and "monday" in cfg:
        return cfg["monday"]
    return cfg.get("default", [
        (dt_time(8, 0), dt_time(11, 50)),
        (dt_time(13, 0), dt_time(14, 35)),
        (dt_time(14, 45), dt_time(17, 0))
    ])


def get_effective_gap_minutes(dt_end, dt_start, work_ranges):
    """
    Calcula cuántos minutos de [dt_end, dt_start] caen estrictamente dentro del horario laboral,
    descontando automáticamente el almuerzo y pausa matutina (11:50 AM a 1:00 PM),
    la pausa de la tarde (2:35 PM a 2:45 PM) y el tiempo fuera de turno.
    Retorna (minutos_efectivos, minutos_totales_reloj, minutos_descontados).
    """
    if dt_start <= dt_end:
        return 0.0, 0.0, 0.0
    day = dt_end.date()
    total_sec = 0.0
    for w_start_t, w_end_t in work_ranges:
        w_start = datetime.combine(day, w_start_t, dt_end.tzinfo)
        w_end = datetime.combine(day, w_end_t, dt_end.tzinfo)
        overlap_start = max(dt_end, w_start)
        overlap_end = min(dt_start, w_end)
        if overlap_end > overlap_start:
            total_sec += (overlap_end - overlap_start).total_seconds()
    
    eff_min = round(total_sec / 60.0, 1)
    raw_min = round((dt_start - dt_end).total_seconds() / 60.0, 1)
    disc_min = round(max(0.0, raw_min - eff_min), 1)
    return eff_min, raw_min, disc_min


def _resolve_lead_names(lead_ids, auth):
    """Resuelve nombres legibles de leads usando caché SQLite local y fallback a Close API."""
    clean_ids = []
    seen = set()
    for lid in (lead_ids or []):
        s_lid = str(lid or "")
        if s_lid.startswith("lead_") and s_lid not in seen:
            seen.add(s_lid)
            clean_ids.append(s_lid)
    if not clean_ids:
        return {}

    cached = db.get_cached_leads(clean_ids)
    names_map = {lid: info.get("display_name") for lid, info in cached.items() if info.get("display_name")}
    missing = [lid for lid in clean_ids if lid not in names_map]
    if not missing or not auth:
        return names_map

    # Priorizar hasta 60 leads faltantes para evitar 429 de rate limit en Close CRM
    to_fetch = missing[:60]

    def _fetch_one(lid):
        try:
            r = requests.get(
                f"{BASE_URL}/lead/{lid}/",
                auth=auth,
                params={"_fields": "id,display_name"},
                timeout=5,
            )
            if r.status_code == 200:
                data = r.json()
                name = data.get("display_name") or data.get("name")
                if name:
                    return lid, name
        except Exception:
            pass
        return lid, None

    newly_resolved = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        for lid, name in pool.map(_fetch_one, to_fetch):
            if name:
                names_map[lid] = name
                newly_resolved[lid] = {"display_name": name}

    if newly_resolved:
        try:
            db.save_cached_leads(newly_resolved)
        except Exception:
            pass

    return names_map


def _filter_dashboard_for_team(result, allowed_user_ids):
    """Devuelve una copia filtrada del dashboard para vistas con visibilidad restringida (ej. Hernán)."""
    if not result:
        return result

    commercials = [c for c in result.get("commercials", []) if (c.get("id") or c.get("user_id")) in allowed_user_ids]
    inactivity = [g for g in result.get("inactivity_records", []) if g.get("user_id") in allowed_user_ids]
    discipline = [d for d in result.get("discipline_records", []) if d.get("user_id") in allowed_user_ids]
    tagged = [t for t in result.get("tagged_records", []) if t.get("user_id") in allowed_user_ids]
    ai_calls = [a for a in result.get("ai_call_audits", []) if a.get("user_id") in allowed_user_ids]
    ai_tags = [a for a in result.get("ai_tag_audits", []) if a.get("user_id") in allowed_user_ids]
    opps = [o for o in result.get("opportunities_list", []) if o.get("user_id") in allowed_user_ids]

    tot_out = sum(c.get("calls_out", 0) for c in commercials)
    tot_in = sum(c.get("calls_in", 0) for c in commercials)
    tot_calls = sum(c.get("calls_total", 0) for c in commercials)
    tot_dur_sec = sum(c.get("gross_dial_time", {}).get("seconds", 0) for c in commercials)
    tot_live_kps = sum(c.get("live_kp", 0) for c in commercials)
    tot_ekp = sum(c.get("ekp", 0) for c in commercials)
    tot_tkp = sum(c.get("tkp", 0) for c in commercials)
    tot_all_kps = sum(c.get("total_kps", 0) for c in commercials)

    base_summary = dict(result.get("summary", {}))
    base_summary.update({
        "total_agents": len(commercials),
        "total_out_calls": tot_out,
        "total_in_calls": tot_in,
        "total_calls": tot_calls,
        "gross_dial_time": format_duration(tot_dur_sec),
        "total_live_kps": tot_live_kps,
        "total_ekp": tot_ekp,
        "total_tkp": tot_tkp,
        "total_all_kps": tot_all_kps,
        "total_emails": sum(c.get("emails_sent", 0) for c in commercials),
        "total_opps_sales": sum(c.get("opps_sales", 0) for c in commercials),
        "total_opps_purchase": sum(c.get("opps_purchase", 0) for c in commercials),
        "total_opps": sum(c.get("opps_total", 0) for c in commercials),
        "total_tasks_set": sum(c.get("tasks_set", 0) for c in commercials),
        "total_tasks_done": sum(c.get("tasks_done", 0) for c in commercials),
        "team_effectiveness": round(100.0 * tot_live_kps / tot_calls, 2) if tot_calls else 0.0,
        "total_inactivity_alerts": len(inactivity),
        "total_critical_alerts": len([g for g in inactivity if g.get("severity") == "Critical"]),
        "total_warning_alerts": len([g for g in inactivity if g.get("severity") == "Warning"]),
        "total_minor_alerts": len([g for g in inactivity if g.get("severity") == "Minor"]),
        "total_live_kp_verified": sum(1 for a in ai_calls if a.get("verdict") == "VERIFICADO"),
        "total_ekp_verified": sum(1 for a in ai_tags if a.get("type") == "EKP" and a.get("verdict") == "VERIFICADO"),
        "total_tkp_verified": sum(1 for a in ai_tags if a.get("type") == "TKP" and a.get("verdict") == "VERIFICADO"),
        "avg_calls_day": round(sum(d.get("calls_total", 0) for c in commercials for d in c.get("daily_breakdown", []) if not d.get("is_excluded")) / max(1, base_summary.get("business_days", 1)), 1),
        "avg_kps_day": round(sum(d.get("total_kps", 0) for c in commercials for d in c.get("daily_breakdown", []) if not d.get("is_excluded")) / max(1, base_summary.get("business_days", 1)), 1),
        "avg_opps_day": round(sum(d.get("opps_total", 0) for c in commercials for d in c.get("daily_breakdown", []) if not d.get("is_excluded")) / max(1, base_summary.get("business_days", 1)), 1),
        "avg_calls_per_agent_day": round(sum(d.get("calls_total", 0) for c in commercials for d in c.get("daily_breakdown", []) if not d.get("is_excluded")) / max(1, base_summary.get("business_days", 1) * max(1, len(commercials))), 1),
        "avg_kps_per_agent_day": round(sum(d.get("total_kps", 0) for c in commercials for d in c.get("daily_breakdown", []) if not d.get("is_excluded")) / max(1, base_summary.get("business_days", 1) * max(1, len(commercials))), 1),
        "avg_opps_per_agent_day": round(sum(d.get("opps_total", 0) for c in commercials for d in c.get("daily_breakdown", []) if not d.get("is_excluded")) / max(1, base_summary.get("business_days", 1) * max(1, len(commercials))), 1),
    })

    filtered_daily_breakdown = []
    for day_rec in result.get("team_daily_breakdown", []):
        day_str = day_rec.get("date")
        matched_user_recs = []
        for c in commercials:
            ur = next((r for r in c.get("daily_breakdown", []) if r.get("date") == day_str), None)
            if ur:
                matched_user_recs.append(ur)

        c_out = sum(r.get("calls_out", 0) for r in matched_user_recs)
        c_in = sum(r.get("calls_in", 0) for r in matched_user_recs)
        c_tot = sum(r.get("calls_total", 0) for r in matched_user_recs)
        dur_s = sum(r.get("gross_dial_time", {}).get("seconds", 0) for r in matched_user_recs)
        l_kp = sum(r.get("live_kp", 0) for r in matched_user_recs)
        ekp = sum(r.get("ekp", 0) for r in matched_user_recs)
        tkp = sum(r.get("tkp", 0) for r in matched_user_recs)
        tot_k = sum(r.get("total_kps", 0) for r in matched_user_recs)
        op_s = sum(r.get("opps_sales", 0) for r in matched_user_recs)
        op_p = sum(r.get("opps_purchase", 0) for r in matched_user_recs)
        op_tot = sum(r.get("opps_total", 0) for r in matched_user_recs)
        act = sum(1 for r in matched_user_recs if r.get("calls_total", 0) > 0 or r.get("total_kps", 0) > 0 or r.get("opps_total", 0) > 0)

        filtered_daily_breakdown.append({
            **day_rec,
            "active_agents": act,
            "calls_out": c_out,
            "calls_in": c_in,
            "calls_total": c_tot,
            "gross_dial_time": format_duration(dur_s),
            "live_kp": l_kp,
            "ekp": ekp,
            "tkp": tkp,
            "total_kps": tot_k,
            "effectiveness": round(100.0 * l_kp / c_tot, 1) if c_tot else 0.0,
            "opps_sales": op_s,
            "opps_purchase": op_p,
            "opps_total": op_tot,
            "avg_calls_per_agent": round(c_tot / max(1, act), 1) if act else 0.0,
            "avg_kps_per_agent": round(tot_k / max(1, act), 1) if act else 0.0,
            "avg_opps_per_agent": round(op_tot / max(1, act), 1) if act else 0.0,
            "agent_records": matched_user_recs,
        })

    ai_summary = {
        "calls_total": len(ai_calls),
        "calls_verified": sum(1 for a in ai_calls if a.get("verdict") == "VERIFICADO"),
        "calls_suspect": sum(1 for a in ai_calls if a.get("verdict") == "SOSPECHOSO"),
        "calls_invalid": sum(1 for a in ai_calls if a.get("verdict") == "INVALIDO"),
        "tags_total": len(ai_tags),
        "tags_verified": sum(1 for a in ai_tags if a.get("verdict") == "VERIFICADO"),
        "tags_suspect": sum(1 for a in ai_tags if a.get("verdict") == "SOSPECHOSO"),
        "tags_invalid": sum(1 for a in ai_tags if a.get("verdict") == "INVALIDO"),
        "ekp_total": sum(1 for a in ai_tags if a.get("type") == "EKP"),
        "ekp_verified": sum(1 for a in ai_tags if a.get("type") == "EKP" and a.get("verdict") == "VERIFICADO"),
        "tkp_total": sum(1 for a in ai_tags if a.get("type") == "TKP"),
        "tkp_verified": sum(1 for a in ai_tags if a.get("type") == "TKP" and a.get("verdict") == "VERIFICADO"),
        "gemini_enabled": any(str(a.get("model_used", "")).startswith("Gemini") for a in (ai_calls + ai_tags)),
    }

    order_map = {agent["id"]: i for i, agent in enumerate(COMMERCIAL_TEAM)}
    filtered_all_daily = []
    for c in commercials:
        for d in c.get("daily_breakdown", []):
            filtered_all_daily.append(d)
    filtered_all_daily.sort(key=lambda x: (-int(x["date"].replace("-", "")), order_map.get(x["user_id"], 99)))

    return {
        **result,
        "commercials": commercials,
        "summary": base_summary,
        "tagged_records": tagged,
        "opportunities_list": opps,
        "inactivity_records": inactivity,
        "discipline_records": discipline,
        "ai_call_audits": ai_calls,
        "ai_tag_audits": ai_tags,
        "ai_summary": ai_summary,
        "agent_days_off": [it for it in result.get("agent_days_off", []) if it.get("user_id") in allowed_user_ids],
        "team_daily_breakdown": filtered_daily_breakdown,
        "all_daily_breakdown": filtered_all_daily,
    }


def get_commercial_dashboard_data(start_date=None, end_date=None, force_refresh=False, include_all_commercials=True):
    """
    Obtiene todas las métricas para el panel comercial de Hernán:
    - Lista ordenada y exclusiva de los comerciales seleccionados.
    - Llamadas: Total, Salientes, Entrantes, Gross Dial Time, Live KP Talk
    - Horarios de inicio y fin: First Call of the day (Time) y Last Call of the day (Time)
    - Alertas de Inactividad >= 10 min (descontando almuerzo 11:50-1:00, pausa 2:35-2:45 y fuera de turno)
    - KPIs #EKP y #TKP con Auditoría IA de evidencias reales en Close CRM
    - Auditoría IA de llamadas Talked to KP (Close Notetaker / Gemini)
    - Total KPs (Talked to KP + EKP + TKP)
    - Emails Enviados
    - Oportunidades: Total, Sales Pipeline, Purchase Pipeline
    - Tareas: Set / Done
    - Metas Diarias: 120 llamadas, 15 KPs (mínimo 50% por llamada), 5 Oportunidades y % de cumplimiento.
    """
    auth = _get_auth()
    if not auth:
        return None

    today = date.today()
    if not end_date:
        end_date = today.isoformat()
    if not start_date:
        start_date = today.isoformat()

    cache_key = f"comm_dash_v9_{start_date}_{end_date}"
    now_ts = time.time()
    if not force_refresh:
        if cache_key in _DASHBOARD_CACHE:
            entry = _DASHBOARD_CACHE[cache_key]
            if now_ts < entry["expires_at"]:
                cached_res = entry["data"]
                return cached_res if include_all_commercials else _filter_dashboard_for_team(cached_res, HERNAN_TEAM_IDS)
        db_cached = db.get_cached_dashboard(cache_key)
        if db_cached:
            _DASHBOARD_CACHE[cache_key] = {"data": db_cached, "expires_at": now_ts + 300}
            return db_cached if include_all_commercials else _filter_dashboard_for_team(db_cached, HERNAN_TEAM_IDS)

    start_iso = f"{start_date}T00:00:00-05:00"
    end_iso = f"{end_date}T23:59:59-05:00"

    try:
        d_start = datetime.strptime(start_date, "%Y-%m-%d").date()
        d_end = datetime.strptime(end_date, "%Y-%m-%d").date()
    except Exception:
        d_start = date.today()
        d_end = date.today()

    if d_start > d_end:
        d_start, d_end = d_end, d_start

    days_list = []
    cur_d = d_start
    while cur_d <= d_end:
        days_list.append(cur_d.strftime("%Y-%m-%d"))
        cur_d += timedelta(days=1)

    excluded_dates = get_excluded_dates()
    excluded_map = {it["date"]: it["label"] for it in excluded_dates}
    excluded_dates_set = set(excluded_map.keys())
    agent_days_off = get_agent_days_off()
    agent_days_off_map = {(it["user_id"], it["date"]): it["label"] for it in agent_days_off}
    business_days = calculate_business_days(start_date, end_date, excluded_dates_set=excluded_dates_set)
    period_target_calls = business_days * DAILY_GOAL_CALLS
    period_target_kps = business_days * DAILY_GOAL_TOTAL_KPS
    period_target_call_kps = business_days * DAILY_GOAL_CALL_KPS
    period_target_opps = business_days * DAILY_GOAL_OPPS

    user_ids = [u["id"] for u in COMMERCIAL_TEAM]

    # --- 1. Reporte de Actividad Close CRM (Comparison) ---
    def fetch_activity_report():
        payload = {
            "type": "comparison",
            "datetime_range": {"start": start_iso, "end": end_iso},
            "users": user_ids,
            "metrics": [
                "calls.outbound.all.count",
                "calls.inbound.all.count",
                "calls.outbound.all.sum_duration",
                "calls.inbound.all.sum_duration",
                "emails.sent.all.count",
                KP_METRIC_KEY
            ]
        }
        try:
            r = requests.post(f"{BASE_URL}/report/activity/", auth=auth, json=payload, timeout=25)
            if r.status_code == 200:
                return {row["user_id"]: row for row in r.json().get("data", [])}
        except Exception as e:
            print(f"Error fetching activity report: {e}")
        return {}

    # --- 2. Oportunidades Creadas (Sales vs Purchase) ---
    def fetch_opportunities():
        opps_data = {
            "sales_by_user": defaultdict(int),
            "purchase_by_user": defaultdict(int),
            "total_by_user": defaultdict(int),
            "list": []
        }
        try:
            skip = 0
            while True:
                r = requests.get(
                    f"{BASE_URL}/opportunity/",
                    auth=auth,
                    params={
                        "date_created__gte": start_iso,
                        "date_created__lte": end_iso,
                        "_limit": 100,
                        "_skip": skip,
                        "_fields": "id,user_id,user_name,lead_id,lead_name,pipeline_id,pipeline_name,status_label,value,note,date_created",
                    },
                    timeout=20
                )
                if r.status_code != 200:
                    break
                data = r.json().get("data", [])
                for opp in data:
                    uid = opp.get("user_id")
                    if uid not in COMMERCIAL_MAP:
                        continue
                    pipe_id = opp.get("pipeline_id")
                    val = (opp.get("value") or 0) / 100.0
                    pipe_type = "Sales" if pipe_id == PIPELINE_SALES_ID else ("Purchase" if pipe_id == PIPELINE_PURCHASE_ID else "Otro")
                    
                    if pipe_id == PIPELINE_SALES_ID:
                        opps_data["sales_by_user"][uid] += 1
                    elif pipe_id == PIPELINE_PURCHASE_ID:
                        opps_data["purchase_by_user"][uid] += 1
                    opps_data["total_by_user"][uid] += 1

                    opps_data["list"].append({
                        "id": opp.get("id"),
                        "user_id": uid,
                        "user_name": opp.get("user_name"),
                        "lead_id": opp.get("lead_id"),
                        "lead_name": opp.get("lead_name") or "Sin Empresa",
                        "pipeline_name": opp.get("pipeline_name") or pipe_type,
                        "pipeline_type": pipe_type,
                        "status_label": opp.get("status_label") or "Activo",
                        "value": val,
                        "note": (opp.get("note") or "").strip(),
                        "date_created": opp.get("date_created")
                    })
                if not r.json().get("has_more") or len(data) < 100:
                    break
                skip += len(data)
        except Exception as e:
            print(f"Error fetching opps: {e}")
        return opps_data

    # --- 3. Notas con #EKP y #TKP (filtradas por asesor comercial) ---
    def _fetch_notes_for_user(uid):
        u_ekp = 0
        u_tkp = 0
        u_recs = []
        skip = 0
        while True:
            r = requests.get(
                f"{BASE_URL}/activity/note/",
                auth=auth,
                params={
                    "user_id": uid,
                    "date_created__gte": start_iso,
                    "date_created__lte": end_iso,
                    "_limit": 100,
                    "_skip": skip,
                    "_fields": "id,user_id,user_name,lead_id,lead_name,note,date_created",
                },
                timeout=15
            )
            if r.status_code != 200:
                break
            notes = r.json().get("data", [])
            for n in notes:
                text = (n.get("note") or "").strip()
                text_lower = text.lower()
                is_ekp = "#ekp" in text_lower or "ekp" in text_lower.split()
                is_tkp = "#tkp" in text_lower or "tkp" in text_lower.split()
                if is_ekp:
                    u_ekp += 1
                    u_recs.append({
                        "activity_id": n.get("id"),
                        "type": "EKP",
                        "user_id": uid,
                        "user_name": n.get("user_name") or COMMERCIAL_MAP.get(uid, {}).get("name", "Asesor"),
                        "date": n.get("date_created"),
                        "lead_id": n.get("lead_id"),
                        "lead_name": n.get("lead_name") or "",
                        "text": text
                    })
                if is_tkp:
                    u_tkp += 1
                    u_recs.append({
                        "activity_id": n.get("id"),
                        "type": "TKP",
                        "user_id": uid,
                        "user_name": n.get("user_name") or COMMERCIAL_MAP.get(uid, {}).get("name", "Asesor"),
                        "date": n.get("date_created"),
                        "lead_id": n.get("lead_id"),
                        "lead_name": n.get("lead_name") or "",
                        "text": text
                    })
            if not r.json().get("has_more") or len(notes) < 100:
                break
            skip += len(notes)
        return uid, u_ekp, u_tkp, u_recs

    def fetch_notes_tags():
        tags_data = {
            "ekp_by_user": defaultdict(int),
            "tkp_by_user": defaultdict(int),
            "records": []
        }
        try:
            with ThreadPoolExecutor(max_workers=4) as n_pool:
                for uid, u_ekp, u_tkp, u_recs in n_pool.map(_fetch_notes_for_user, [u["id"] for u in COMMERCIAL_TEAM]):
                    if u_ekp:
                        tags_data["ekp_by_user"][uid] = u_ekp
                    if u_tkp:
                        tags_data["tkp_by_user"][uid] = u_tkp
                    if u_recs:
                        tags_data["records"].extend(u_recs)
        except Exception as e:
            print(f"Error fetching notes tags: {e}")
        return tags_data

    # --- 4. Tareas Set (creadas por asesor comercial en el periodo, en 1 sola petición vía total_results) ---
    def _fetch_tasks_set_for_user(uid):
        try:
            r = requests.get(
                f"{BASE_URL}/task/",
                auth=auth,
                params={
                    "created_by": uid,
                    "date_created__gte": start_iso,
                    "date_created__lte": end_iso,
                    "_limit": 1,
                    "_fields": "id",
                },
                timeout=12
            )
            if r.status_code == 200:
                body = r.json()
                tot = body.get("total_results")
                if tot is not None:
                    return uid, int(tot)
                return uid, len(body.get("data", []))
        except Exception:
            pass
        return uid, 0

    def fetch_tasks_set():
        tasks_by_user = defaultdict(int)
        try:
            with ThreadPoolExecutor(max_workers=4) as ts_pool:
                for uid, cnt in ts_pool.map(_fetch_tasks_set_for_user, [u["id"] for u in COMMERCIAL_TEAM]):
                    tasks_by_user[uid] = cnt
        except Exception as e:
            print(f"Error fetching tasks set: {e}")
        return tasks_by_user

    # --- 5. Tareas Done (completadas por asesor comercial en el periodo, en 1 sola petición vía total_results) ---
    def _fetch_tasks_done_for_user(uid):
        try:
            r = requests.get(
                f"{BASE_URL}/task/",
                auth=auth,
                params={
                    "assigned_to": uid,
                    "is_complete": "true",
                    "date_updated__gte": start_iso,
                    "date_updated__lte": end_iso,
                    "_limit": 1,
                    "_fields": "id",
                },
                timeout=12
            )
            if r.status_code == 200:
                body = r.json()
                tot = body.get("total_results")
                if tot is not None:
                    return uid, int(tot)
                return uid, len(body.get("data", []))
        except Exception:
            pass
        return uid, 0

    def fetch_tasks_done():
        done_by_user = defaultdict(int)
        try:
            with ThreadPoolExecutor(max_workers=4) as td_pool:
                for uid, cnt in td_pool.map(_fetch_tasks_done_for_user, [u["id"] for u in COMMERCIAL_TEAM]):
                    done_by_user[uid] = cnt
        except Exception as e:
            print(f"Error fetching tasks done: {e}")
        return done_by_user

    # --- 6. Análisis de Inactividad entre Llamadas & Horas Primera/Última Llamada ---
    def fetch_call_inactivity():
        user_day_calls = defaultdict(list)
        calls_by_user = defaultdict(list)
        all_gaps = []
        gaps_by_user = defaultdict(list)
        first_last_by_user = defaultdict(dict)
        kp_calls = []

        local_tz = timezone(timedelta(hours=-5))
        now_local = datetime.now(local_tz)
        today_str = now_local.strftime("%Y-%m-%d")

        def _fetch_calls_for_day(day_s, force_fresh=False):
            if not force_fresh and day_s < today_str:
                if day_s in _DAY_CALLS_CACHE:
                    return list(_DAY_CALLS_CACHE[day_s])
                db_calls = db.get_cached_day_calls(day_s)
                if db_calls is not None:
                    if len(_DAY_CALLS_CACHE) >= 4:
                        _DAY_CALLS_CACHE.clear()
                    _DAY_CALLS_CACHE[day_s] = list(db_calls)
                    return list(db_calls)

            s_iso = f"{day_s}T00:00:00-05:00"
            e_iso = f"{day_s}T23:59:59-05:00"
            skip = 0
            day_calls = []
            try:
                while True:
                    r = requests.get(
                        f"{BASE_URL}/activity/call/",
                        auth=auth,
                        params={
                            "date_created__gte": s_iso,
                            "date_created__lte": e_iso,
                            "_limit": 100,
                            "_skip": skip,
                            "_fields": "id,user_id,user_name,lead_id,lead_name,date_created,outcome_id,duration,direction,remote_phone,remote_phone_formatted,has_recording,recording_url,disposition,note",
                        },
                        timeout=25
                    )
                    if r.status_code != 200:
                        break
                    items = r.json().get("data", [])
                    day_calls.extend(items)
                    if not r.json().get("has_more") or len(items) < 100:
                        break
                    skip += len(items)
            except Exception as e:
                print(f"Error fetching calls for day {day_s}: {e}")

            if day_s < today_str and day_calls is not None:
                if len(_DAY_CALLS_CACHE) >= 4:
                    _DAY_CALLS_CACHE.clear()
                _DAY_CALLS_CACHE[day_s] = list(day_calls)
                db.save_cached_day_calls(day_s, day_calls)
            return day_calls

        raw_calls = []
        if len(days_list) <= 1:
            raw_calls = _fetch_calls_for_day(days_list[0] if days_list else today_str, force_fresh=force_refresh)
        else:
            with ThreadPoolExecutor(max_workers=min(8, len(days_list))) as d_pool:
                for day_calls in d_pool.map(lambda d: _fetch_calls_for_day(d, force_fresh=force_refresh), days_list):
                    raw_calls.extend(day_calls)

        try:
            for c in raw_calls:
                uid = c.get("user_id")
                raw_date = c.get("date_created")
                if not uid or not raw_date or uid not in COMMERCIAL_MAP:
                    continue
                try:
                    clean_dt = raw_date.replace("Z", "+00:00")
                    dt_utc = datetime.fromisoformat(clean_dt)
                    dt_local = dt_utc.astimezone(local_tz)
                    day_str = dt_local.strftime("%Y-%m-%d")
                    # Si el comercial tiene marcado día libre en esta fecha, sus llamadas no cuentan en reportes ni pausas
                    if (uid, day_str) in agent_days_off_map:
                        continue
                    if c.get("outcome_id") == KP_OUTCOME_ID:
                        kp_calls.append(c)
                    time_str = dt_local.strftime("%I:%M %p")
                    dur_sec = int(c.get("duration") or 0)
                    dur_human = f"{dur_sec // 60}m {dur_sec % 60:02d}s" if dur_sec else "0s"
                    is_kp = c.get("outcome_id") == KP_OUTCOME_ID

                    calls_by_user[uid].append({
                        "id": c.get("id"),
                        "date": day_str,
                        "time": time_str,
                        "datetime": dt_local.strftime("%Y-%m-%d %I:%M %p"),
                        "direction": c.get("direction") or "outbound",
                        "duration": dur_sec,
                        "duration_human": dur_human,
                        "phone": c.get("remote_phone_formatted") or c.get("remote_phone") or "-",
                        "lead_id": c.get("lead_id"),
                        "lead_name": c.get("lead_name") or ("Ver Lead en Close" if c.get("lead_id") else "Sin Lead"),
                        "is_kp": is_kp,
                        "disposition": c.get("disposition") or "",
                        "outcome_label": (
                            "Live KP Talk" if is_kp else
                            ("Ocupado" if c.get("disposition") == "busy" else
                            ("Bloqueado" if c.get("disposition") == "blocked" else
                            ("Buzón de Voz" if c.get("disposition") == "voicemail" else
                            ("Contestada" if dur_sec > 0 else "Sin Respuesta"))))
                        ),
                        "close_url": f"https://app.close.com/lead/{c.get('lead_id')}/" if c.get("lead_id") else "https://app.close.com/",
                        "dt_sort": dt_local,
                    })
                    user_day_calls[(uid, day_str)].append((dt_local, c))
                except Exception:
                    pass

            # Analizar intervalos entre llamadas para cada asesor por cada día laboral
            for (uid, day_str), ucalls in user_day_calls.items():
                ucalls.sort(key=lambda x: x[0])
                if not ucalls:
                    continue

                w_ranges = get_work_ranges(uid, ucalls[0][0])
                first_dt = ucalls[0][0]
                last_dt = ucalls[-1][0]

                # Guardar First y Last call de cada día
                if uid not in first_last_by_user or day_str >= first_last_by_user[uid].get("day", ""):
                    first_last_by_user[uid] = {
                        "day": day_str,
                        "first_call_time": first_dt.strftime("%I:%M %p"),
                        "last_call_time": last_dt.strftime("%I:%M %p"),
                        "first_dt": first_dt,
                        "last_dt": last_dt
                    }

                # A. Alerta de Demora en Inicio de Turno (si primera llamada es >= 10 min tras hora de entrada)
                shift_start_t = w_ranges[0][0]
                shift_start_dt = datetime.combine(first_dt.date(), shift_start_t, local_tz)
                if first_dt > shift_start_dt:
                    init_delay_min = round((first_dt - shift_start_dt).total_seconds() / 60.0, 1)
                    if init_delay_min >= 10.0:
                        u_name = ucalls[0][1].get("user_name") or COMMERCIAL_MAP.get(uid, {}).get("name", "Asesor")
                        raw_human = f"{int(init_delay_min // 60)}h {int(init_delay_min % 60):02d}m" if init_delay_min >= 60 else f"{int(init_delay_min)} min"
                        if init_delay_min >= 60:
                            init_sev = "Critical"
                            init_ptype = "Inicio Muy Tardío (>1h)"
                        elif init_delay_min >= 30:
                            init_sev = "Warning"
                            init_ptype = "Inicio Tardío (30-60m)"
                        else:
                            init_sev = "Minor"
                            init_ptype = "Inicio Tardío (10-30m)"
                        init_gap = {
                            "user_id": uid,
                            "user_name": u_name,
                            "date": day_str,
                            "gap_minutes": init_delay_min,
                            "raw_minutes": init_delay_min,
                            "raw_human": raw_human,
                            "discounted_minutes": 0.0,
                            "discounted_human": "",
                            "gap_human": raw_human,
                            "from_time": shift_start_dt.strftime("%I:%M %p"),
                            "to_time": first_dt.strftime("%I:%M %p"),
                            "pause_type": init_ptype,
                            "severity": init_sev,
                            "is_lunch": False,
                            "phone_before": "Inicio de Turno",
                            "phone_after": ucalls[0][1].get("remote_phone_formatted") or ucalls[0][1].get("remote_phone") or "N/A",
                            "lead_before": f"Turno programado {shift_start_dt.strftime('%I:%M %p')}",
                            "lead_after": ucalls[0][1].get("lead_name") or ucalls[0][1].get("lead_id") or "Primer Lead",
                            "lead_id_before": None,
                            "lead_id_after": ucalls[0][1].get("lead_id"),
                        }
                        gaps_by_user[uid].append(init_gap)
                        all_gaps.append(init_gap)

                # B. Intervalos entre llamadas a lo largo del día (>= 10 min)
                for i in range(len(ucalls) - 1):
                    dt1, c1 = ucalls[i]
                    dt2, c2 = ucalls[i+1]

                    dur1 = timedelta(seconds=c1.get("duration") or 0)
                    end1 = dt1 + dur1

                    # Caso especial: El intervalo cruza la ventana de almuerzo (11:50 AM a 1:00 PM)
                    lunch_start_dt = datetime.combine(end1.date(), dt_time(11, 50), local_tz)
                    lunch_end_dt = datetime.combine(end1.date(), dt_time(13, 0), local_tz)
                    if end1 < lunch_end_dt and dt2 > lunch_start_dt:
                        # 1. Tramo antes de almuerzo (si cortó >= 10m antes de las 11:50 AM)
                        if end1 < lunch_start_dt:
                            gap_pre = round((lunch_start_dt - end1).total_seconds() / 60.0, 1)
                            if gap_pre >= 10.0:
                                raw_human = f"{int(gap_pre // 60)}h {int(gap_pre % 60):02d}m" if gap_pre >= 60 else f"{int(gap_pre)} min"
                                sev = "Critical" if gap_pre >= 60 else "Warning" if gap_pre >= 30 else "Minor"
                                ptype = f"Corte antes de Almuerzo ({'Crítica >1h' if gap_pre >= 60 else '30-60m' if gap_pre >= 30 else '10-30m'})"
                                u_name = c1.get("user_name") or COMMERCIAL_MAP.get(uid, {}).get("name", "Asesor")
                                gap_item_pre = {
                                    "user_id": uid,
                                    "user_name": u_name,
                                    "date": day_str,
                                    "gap_minutes": gap_pre,
                                    "raw_minutes": gap_pre,
                                    "raw_human": raw_human,
                                    "discounted_minutes": 0.0,
                                    "discounted_human": "",
                                    "gap_human": raw_human,
                                    "from_time": end1.strftime("%I:%M %p"),
                                    "to_time": lunch_start_dt.strftime("%I:%M %p"),
                                    "pause_type": ptype,
                                    "severity": sev,
                                    "is_lunch": False,
                                    "phone_before": c1.get("remote_phone_formatted") or c1.get("remote_phone") or "N/A",
                                    "phone_after": "Salida a Almuerzo (11:50 AM)",
                                    "lead_before": c1.get("lead_name") or c1.get("lead_id") or "Sin Lead",
                                    "lead_after": "Almuerzo programado 11:50 AM",
                                    "lead_id_before": c1.get("lead_id"),
                                    "lead_id_after": None,
                                }
                                gaps_by_user[uid].append(gap_item_pre)
                                all_gaps.append(gap_item_pre)

                        # 2. Tramo después de almuerzo (si regresó >= 10m después de la 1:00 PM)
                        if dt2 > lunch_end_dt:
                            gap_post = round((dt2 - lunch_end_dt).total_seconds() / 60.0, 1)
                            if gap_post >= 10.0:
                                raw_human = f"{int(gap_post // 60)}h {int(gap_post % 60):02d}m" if gap_post >= 60 else f"{int(gap_post)} min"
                                sev = "Critical" if gap_post >= 60 else "Warning" if gap_post >= 30 else "Minor"
                                ptype = f"Regreso Tardío de Almuerzo ({'Crítica >1h' if gap_post >= 60 else '30-60m' if gap_post >= 30 else '10-30m'})"
                                u_name = c2.get("user_name") or COMMERCIAL_MAP.get(uid, {}).get("name", "Asesor")
                                gap_item_post = {
                                    "user_id": uid,
                                    "user_name": u_name,
                                    "date": day_str,
                                    "gap_minutes": gap_post,
                                    "raw_minutes": gap_post,
                                    "raw_human": raw_human,
                                    "discounted_minutes": 0.0,
                                    "discounted_human": "",
                                    "gap_human": raw_human,
                                    "from_time": lunch_end_dt.strftime("%I:%M %p"),
                                    "to_time": dt2.strftime("%I:%M %p"),
                                    "pause_type": ptype,
                                    "severity": sev,
                                    "is_lunch": False,
                                    "phone_before": "Retorno de Almuerzo (01:00 PM)",
                                    "phone_after": c2.get("remote_phone_formatted") or c2.get("remote_phone") or "N/A",
                                    "lead_before": "Retorno programado 01:00 PM",
                                    "lead_after": c2.get("lead_name") or c2.get("lead_id") or "Sin Lead",
                                    "lead_id_before": None,
                                    "lead_id_after": c2.get("lead_id"),
                                }
                                gaps_by_user[uid].append(gap_item_post)
                                all_gaps.append(gap_item_post)
                        continue

                    eff_minutes, raw_diff_minutes, disc_minutes = get_effective_gap_minutes(end1, dt2, w_ranges)

                    if eff_minutes >= 10.0:
                        if eff_minutes >= 60.0:
                            severity = "Critical"
                            pause_type = "Crítica (>1h)"
                        elif eff_minutes >= 30.0:
                            severity = "Warning"
                            pause_type = "Pausa Larga (30-60m)"
                        else:
                            severity = "Minor"
                            pause_type = "Pausa Corta (10-30m)"

                        disc_human = f"-{int(disc_minutes // 60)}h {int(disc_minutes % 60):02d}m" if disc_minutes >= 60 else f"-{int(disc_minutes)}m" if disc_minutes > 0 else ""
                        raw_human = f"{int(raw_diff_minutes // 60)}h {int(raw_diff_minutes % 60):02d}m" if raw_diff_minutes >= 60 else f"{int(raw_diff_minutes)} min"

                        u_name = c1.get("user_name") or COMMERCIAL_MAP.get(uid, {}).get("name", "Asesor")
                        gap_item = {
                            "user_id": uid,
                            "user_name": u_name,
                            "date": day_str,
                            "gap_minutes": eff_minutes,
                            "raw_minutes": raw_diff_minutes,
                            "raw_human": raw_human,
                            "discounted_minutes": disc_minutes,
                            "discounted_human": disc_human,
                            "gap_human": f"{int(eff_minutes // 60)}h {int(eff_minutes % 60):02d}m" if eff_minutes >= 60 else f"{int(eff_minutes)} min",
                            "from_time": end1.strftime("%I:%M %p"),
                            "to_time": dt2.strftime("%I:%M %p"),
                            "pause_type": pause_type,
                            "severity": severity,
                            "is_lunch": False,
                            "phone_before": c1.get("remote_phone_formatted") or c1.get("remote_phone") or "N/A",
                            "phone_after": c2.get("remote_phone_formatted") or c2.get("remote_phone") or "N/A",
                            "lead_before": c1.get("lead_name") or c1.get("lead_id") or "Sin Lead",
                            "lead_after": c2.get("lead_name") or c2.get("lead_id") or "Sin Lead",
                            "lead_id_before": c1.get("lead_id"),
                            "lead_id_after": c2.get("lead_id"),
                        }
                        gaps_by_user[uid].append(gap_item)
                        all_gaps.append(gap_item)

                # Si la última llamada del día fue antes de almuerzo y no hubo llamadas en la tarde
                if ucalls:
                    last_call_end = ucalls[-1][0] + timedelta(seconds=ucalls[-1][1].get("duration") or 0)
                    lunch_start_dt = datetime.combine(last_call_end.date(), dt_time(11, 50), local_tz)
                    if last_call_end < lunch_start_dt and (day_str < today_str or now_local >= lunch_start_dt):
                        gap_pre = round((lunch_start_dt - last_call_end).total_seconds() / 60.0, 1)
                        if gap_pre >= 10.0:
                            raw_human = f"{int(gap_pre // 60)}h {int(gap_pre % 60):02d}m" if gap_pre >= 60 else f"{int(gap_pre)} min"
                            sev = "Critical" if gap_pre >= 60 else "Warning" if gap_pre >= 30 else "Minor"
                            ptype = f"Corte antes de Almuerzo ({'Crítica >1h' if gap_pre >= 60 else '30-60m' if gap_pre >= 30 else '10-30m'})"
                            u_name = ucalls[-1][1].get("user_name") or COMMERCIAL_MAP.get(uid, {}).get("name", "Asesor")
                            gap_item_pre = {
                                "user_id": uid,
                                "user_name": u_name,
                                "date": day_str,
                                "gap_minutes": gap_pre,
                                "raw_minutes": gap_pre,
                                "raw_human": raw_human,
                                "discounted_minutes": 0.0,
                                "discounted_human": "",
                                "gap_human": raw_human,
                                "from_time": last_call_end.strftime("%I:%M %p"),
                                "to_time": lunch_start_dt.strftime("%I:%M %p"),
                                "pause_type": ptype,
                                "severity": sev,
                                "is_lunch": False,
                                "phone_before": ucalls[-1][1].get("remote_phone_formatted") or ucalls[-1][1].get("remote_phone") or "N/A",
                                "phone_after": "Salida a Almuerzo (11:50 AM)",
                                "lead_before": ucalls[-1][1].get("lead_name") or ucalls[-1][1].get("lead_id") or "Sin Lead",
                                "lead_after": "Almuerzo programado 11:50 AM",
                                "lead_id_before": ucalls[-1][1].get("lead_id"),
                                "lead_id_after": None,
                            }
                            gaps_by_user[uid].append(gap_item_pre)
                            all_gaps.append(gap_item_pre)

            # C. Cálculo de Checkpoints de Jornada: 1ra AM, Última AM, 1ra PM, Última PM
            all_daily_records = []
            user_latest_checkpoints = {}

            all_days = sorted(list(set(k[1] for k in user_day_calls.keys())), reverse=True)
            if not all_days:
                all_days = [end_date]

            now_local = datetime.now(local_tz)
            today_str = now_local.strftime("%Y-%m-%d")

            for day_str in all_days:
                try:
                    day_date = datetime.strptime(day_str, "%Y-%m-%d").date()
                except Exception:
                    continue

                for agent in COMMERCIAL_TEAM:
                    uid = agent["id"]
                    u_name = agent["name"]
                    ucalls = sorted(user_day_calls.get((uid, day_str), []), key=lambda x: x[0])

                    dummy_dt = datetime.combine(day_date, dt_time(10, 0), local_tz)
                    w_ranges = get_work_ranges(uid, dummy_dt)
                    shift_start_t = w_ranges[0][0]
                    lunch_start_t = dt_time(11, 50)
                    lunch_end_t = dt_time(13, 0)
                    shift_end_t = w_ranges[-1][1]

                    am_calls = [x for x in ucalls if x[0].time() < lunch_end_t]
                    pm_calls = [x for x in ucalls if x[0].time() >= lunch_end_t]

                    # 1. Primera Llamada de la Mañana (Entrada)
                    entry_dt = datetime.combine(day_date, shift_start_t, local_tz)
                    if am_calls:
                        f_am_dt = am_calls[0][0]
                        f_am_time = f_am_dt.strftime("%I:%M %p")
                        diff_m = int((f_am_dt - entry_dt).total_seconds() / 60)
                        if diff_m <= 10:
                            f_am_status = "ok"
                            f_am_label = "A tiempo"
                            f_am_color = "#059669"
                        elif diff_m <= 30:
                            f_am_status = "warning"
                            f_am_label = f"+{diff_m}m tarde"
                            f_am_color = "#d97706"
                        else:
                            f_am_status = "danger"
                            f_am_label = f"+{diff_m // 60}h {diff_m % 60:02d}m tarde" if diff_m >= 60 else f"+{diff_m}m tarde"
                            f_am_color = "#dc2626"
                        f_am_info = {"time": f_am_time, "label": f_am_label, "status": f_am_status, "color": f_am_color, "diff_m": diff_m}
                    else:
                        f_am_info = {"time": "-", "label": "Sin llamadas AM", "status": "danger", "color": "#94a3b8", "diff_m": 0}

                    # 2. Última Llamada de la Mañana (Almuerzo / Pausa 11:50)
                    lunch_dt = datetime.combine(day_date, lunch_start_t, local_tz)
                    if am_calls:
                        l_am_dt = am_calls[-1][0]
                        l_am_time = l_am_dt.strftime("%I:%M %p")
                        if l_am_dt >= lunch_dt - timedelta(minutes=15):
                            l_am_status = "ok"
                            l_am_label = "Hasta almuerzo"
                            l_am_color = "#059669"
                            early_m = 0
                        else:
                            early_m = int((lunch_dt - l_am_dt).total_seconds() / 60)
                            if early_m <= 30:
                                l_am_status = "warning"
                                l_am_label = f"Cortó {early_m}m antes"
                                l_am_color = "#d97706"
                            else:
                                l_am_status = "danger"
                                l_am_label = f"Cortó {early_m // 60}h {early_m % 60:02d}m antes" if early_m >= 60 else f"Cortó {early_m}m antes"
                                l_am_color = "#dc2626"
                        l_am_info = {"time": l_am_time, "label": l_am_label, "status": l_am_status, "color": l_am_color, "diff_m": early_m}
                    else:
                        l_am_info = {"time": "-", "label": "Sin llamadas AM", "status": "danger", "color": "#94a3b8", "diff_m": 0}

                    # 3. Primera Llamada de la Tarde (Retorno Almuerzo 1:00 PM)
                    ret_dt = datetime.combine(day_date, lunch_end_t, local_tz)
                    if pm_calls:
                        f_pm_dt = pm_calls[0][0]
                        f_pm_time = f_pm_dt.strftime("%I:%M %p")
                        diff_pm = int((f_pm_dt - ret_dt).total_seconds() / 60)
                        if diff_pm <= 15:
                            f_pm_status = "ok"
                            f_pm_label = "A tiempo"
                            f_pm_color = "#059669"
                        elif diff_pm <= 30:
                            f_pm_status = "warning"
                            f_pm_label = f"+{diff_pm}m tarde"
                            f_pm_color = "#d97706"
                        else:
                            f_pm_status = "danger"
                            f_pm_label = f"+{diff_pm // 60}h {diff_pm % 60:02d}m tarde" if diff_pm >= 60 else f"+{diff_pm}m tarde"
                            f_pm_color = "#dc2626"
                        f_pm_info = {"time": f_pm_time, "label": f_pm_label, "status": f_pm_status, "color": f_pm_color, "diff_m": diff_pm}
                    else:
                        if day_str == today_str and now_local.time() < dt_time(13, 30):
                            f_pm_info = {"time": "-", "label": "En curso", "status": "neutral", "color": "#64748b", "diff_m": 0}
                        else:
                            f_pm_info = {"time": "-", "label": "Sin llamadas PM", "status": "danger", "color": "#94a3b8", "diff_m": 0}

                    # 4. Última Llamada de la Tarde (Salida / Cierre)
                    exit_dt = datetime.combine(day_date, shift_end_t, local_tz)
                    if pm_calls:
                        l_pm_dt = pm_calls[-1][0]
                        l_pm_time = l_pm_dt.strftime("%I:%M %p")
                        if l_pm_dt >= exit_dt - timedelta(minutes=15):
                            l_pm_status = "ok"
                            l_pm_label = "Salida normal"
                            l_pm_color = "#059669"
                            early_exit = 0
                        else:
                            early_exit = int((exit_dt - l_pm_dt).total_seconds() / 60)
                            if early_exit <= 30:
                                l_pm_status = "warning"
                                l_pm_label = f"Cortó {early_exit}m antes"
                                l_pm_color = "#d97706"
                            else:
                                l_pm_status = "danger"
                                l_pm_label = f"Cortó {early_exit // 60}h {early_exit % 60:02d}m antes" if early_exit >= 60 else f"Cortó {early_exit}m antes"
                                l_pm_color = "#dc2626"
                        l_pm_info = {"time": l_pm_time, "label": l_pm_label, "status": l_pm_status, "color": l_pm_color, "diff_m": early_exit}
                    else:
                        if day_str == today_str and now_local.time() < shift_end_t:
                            l_pm_info = {"time": "-", "label": "En curso", "status": "neutral", "color": "#64748b", "diff_m": 0}
                        else:
                            l_pm_info = {"time": "-", "label": "Sin llamadas PM", "status": "danger", "color": "#94a3b8", "diff_m": 0}

                    record = {
                        "user_id": uid,
                        "user_name": u_name,
                        "date": day_str,
                        "schedule_label": COMMERCIAL_SCHEDULES.get(uid, {}).get("schedule_label", "8:00 AM - 5:00 PM"),
                        "scheduled_entry": shift_start_t.strftime("%I:%M %p"),
                        "scheduled_lunch": "11:50 AM - 1:00 PM",
                        "scheduled_exit": shift_end_t.strftime("%I:%M %p"),
                        "calls_am": len(am_calls),
                        "calls_pm": len(pm_calls),
                        "calls_total": len(ucalls),
                        "first_am": f_am_info,
                        "last_am": l_am_info,
                        "first_pm": f_pm_info,
                        "last_pm": l_pm_info,
                    }
                    all_daily_records.append(record)

                    if uid not in user_latest_checkpoints or day_str >= user_latest_checkpoints[uid]["date"]:
                        user_latest_checkpoints[uid] = record
        except Exception as e:
            print(f"Error analyzing discipline checkpoints: {e}")

        all_gaps.sort(key=lambda x: (x["date"], x["gap_minutes"]), reverse=True)
        order_map = {agent["id"]: i for i, agent in enumerate(COMMERCIAL_TEAM)}
        all_daily_records.sort(key=lambda x: (x["date"], -order_map.get(x["user_id"], 99)), reverse=True)

        return {
            "by_user": gaps_by_user,
            "all_gaps": all_gaps,
            "kp_calls": kp_calls,
            "first_last": first_last_by_user,
            "daily_records": all_daily_records,
            "latest_by_user": user_latest_checkpoints,
            "calls_by_user": calls_by_user,
            "user_day_calls": user_day_calls,
        }

    # Ejecución paralela
    with ThreadPoolExecutor(max_workers=6) as executor:
        f_act = executor.submit(fetch_activity_report)
        f_opps = executor.submit(fetch_opportunities)
        f_notes = executor.submit(fetch_notes_tags)
        f_tset = executor.submit(fetch_tasks_set)
        f_tdone = executor.submit(fetch_tasks_done)
        f_gaps = executor.submit(fetch_call_inactivity)

        activity_report = f_act.result()
        opps_data = f_opps.result()
        notes_tags = f_notes.result()
        tasks_set = f_tset.result()
        tasks_done = f_tdone.result()
        call_gaps = f_gaps.result()

    local_tz = timezone(timedelta(hours=-5))

    # Regla de negocio: Máximo 1 KP por día por Lead (sin importar cuántos KPs realice
    # el asesor en ese mismo lead el mismo día). Prioridad: Live KP (llamada más larga) > #EKP > #TKP.
    def _local_day_str(raw_dt):
        try:
            clean = (raw_dt or "").replace("Z", "+00:00")
            return datetime.fromisoformat(clean).astimezone(local_tz).strftime("%Y-%m-%d")
        except Exception:
            return (raw_dt or "")[:10]

    claimed_user_day_lead = set()
    live_kp_by_user_day = defaultdict(int)
    live_kp_by_user = defaultdict(int)

    raw_kp_calls = sorted(
        call_gaps.get("kp_calls", []),
        key=lambda x: (int(x.get("duration") or 0), x.get("date_created") or ""),
        reverse=True,
    )
    dedup_kp_calls = []
    for c in raw_kp_calls:
        uid = c.get("user_id")
        day_s = _local_day_str(c.get("date_created"))
        lead_key = c.get("lead_id") or c.get("id")
        dedup_key = (uid, day_s, lead_key)
        if dedup_key in claimed_user_day_lead:
            continue
        claimed_user_day_lead.add(dedup_key)
        dedup_kp_calls.append(c)
        live_kp_by_user_day[(uid, day_s)] += 1
        live_kp_by_user[uid] += 1
    call_gaps["kp_calls"] = dedup_kp_calls

    raw_tag_recs = sorted(
        notes_tags.get("records", []),
        key=lambda x: (0 if (x.get("type") or "").upper() == "EKP" else 1, x.get("date") or ""),
    )
    dedup_tag_recs = []
    dedup_ekp_by_user = defaultdict(int)
    dedup_tkp_by_user = defaultdict(int)
    for rec in raw_tag_recs:
        uid = rec.get("user_id")
        day_s = _local_day_str(rec.get("date"))
        lead_key = rec.get("lead_id") or rec.get("activity_id")
        dedup_key = (uid, day_s, lead_key)
        if dedup_key in claimed_user_day_lead:
            continue
        claimed_user_day_lead.add(dedup_key)
        dedup_tag_recs.append(rec)
        t = (rec.get("type") or "").upper()
        if t == "EKP":
            dedup_ekp_by_user[uid] += 1
        elif t == "TKP":
            dedup_tkp_by_user[uid] += 1
    notes_tags["records"] = dedup_tag_recs
    notes_tags["ekp_by_user"] = dedup_ekp_by_user
    notes_tags["tkp_by_user"] = dedup_tkp_by_user

    # Resolver nombres de leads priorizando llamadas KP y notas #EKP/#TKP primero
    needed_lead_ids = []
    for c in call_gaps.get("kp_calls", []):
        if c.get("lead_id") and (not c.get("lead_name") or str(c.get("lead_name")).startswith("lead_")):
            needed_lead_ids.append(c["lead_id"])
    for rec in notes_tags.get("records", []):
        if rec.get("lead_id") and (not rec.get("lead_name") or rec.get("lead_name") in ("Sin Nombre", "Lead") or str(rec.get("lead_name")).startswith("lead_")):
            needed_lead_ids.append(rec["lead_id"])
    for g in call_gaps.get("all_gaps", []):
        if g.get("lead_id_before") and str(g.get("lead_before", "")).startswith("lead_"):
            needed_lead_ids.append(g["lead_id_before"])
        if g.get("lead_id_after") and str(g.get("lead_after", "")).startswith("lead_"):
            needed_lead_ids.append(g["lead_id_after"])
    for uid, ucalls in call_gaps.get("calls_by_user", {}).items():
        ucalls.sort(key=lambda x: x["dt_sort"], reverse=True)
        for call in ucalls[:30]:
            lid = call.get("lead_id")
            if lid and (not call.get("lead_name") or call.get("lead_name") in ("Sin Lead", "Ver Lead en Close") or str(call.get("lead_name")).startswith("lead_")):
                needed_lead_ids.append(lid)

    lead_names_map = _resolve_lead_names(needed_lead_ids, auth)
    for c in call_gaps.get("kp_calls", []):
        lid = c.get("lead_id")
        if lid and lid in lead_names_map:
            c["lead_name"] = lead_names_map[lid]
    for rec in notes_tags.get("records", []):
        lid = rec.get("lead_id")
        if lid and lid in lead_names_map:
            rec["lead_name"] = lead_names_map[lid]
    for g in call_gaps.get("all_gaps", []):
        if g.get("lead_id_before") in lead_names_map:
            g["lead_before"] = lead_names_map[g["lead_id_before"]]
        if g.get("lead_id_after") in lead_names_map:
            g["lead_after"] = lead_names_map[g["lead_id_after"]]

    for uid, ucalls in call_gaps.get("calls_by_user", {}).items():
        for call in ucalls:
            lid = call.get("lead_id")
            if lid and lid in lead_names_map:
                call["lead_name"] = lead_names_map[lid]
        ucalls.sort(key=lambda x: x["dt_sort"], reverse=True)

    # Auditoría con IA en paralelo: Talked to KP + #EKP / #TKP
    ai_call_audits = []
    ai_tag_audits = []
    with ThreadPoolExecutor(max_workers=2) as ai_pool:
        f_ai_calls = ai_pool.submit(
            ai_verifier.verify_kp_calls_batch,
            call_gaps.get("kp_calls", []),
            force=force_refresh,
        )
        f_ai_tags = ai_pool.submit(
            ai_verifier.verify_tagged_kps_batch,
            notes_tags.get("records", []),
            force=force_refresh,
        )
        try:
            ai_call_audits = f_ai_calls.result()
        except Exception as e:
            print(f"Error in AI KP call verification: {e}")
        try:
            ai_tag_audits = f_ai_tags.result()
        except Exception as e:
            print(f"Error in AI EKP/TKP verification: {e}")

    call_audits_by_user = defaultdict(lambda: {"VERIFICADO": 0, "SOSPECHOSO": 0, "INVALIDO": 0})
    for a in ai_call_audits:
        call_audits_by_user[a.get("user_id")][a.get("verdict", "SOSPECHOSO")] += 1

    tag_audits_by_user_type = defaultdict(int)
    for a in ai_tag_audits:
        if a.get("verdict") == "VERIFICADO":
            tag_audits_by_user_type[(a.get("user_id"), a.get("type"))] += 1

    # Pre-indexar oportunidades por asesor y por día (en hora local UTC-5)
    opps_by_user_day = defaultdict(lambda: {"sales": 0, "purchase": 0, "total": 0})
    for op in opps_data.get("list", []):
        uid = op.get("user_id")
        raw_d = op.get("date_created")
        if not uid or not raw_d:
            continue
        try:
            clean_dt = raw_d.replace("Z", "+00:00")
            dt_local = datetime.fromisoformat(clean_dt).astimezone(local_tz)
            day_str = dt_local.strftime("%Y-%m-%d")
            pipe_type = op.get("pipeline_type", "")
            if pipe_type == "Sales":
                opps_by_user_day[(uid, day_str)]["sales"] += 1
            elif pipe_type == "Purchase":
                opps_by_user_day[(uid, day_str)]["purchase"] += 1
            opps_by_user_day[(uid, day_str)]["total"] += 1
        except Exception:
            pass

    # Pre-indexar notas #EKP y #TKP por asesor y por día (en hora local UTC-5)
    tags_by_user_day = defaultdict(lambda: {"ekp": 0, "tkp": 0, "total": 0})
    for rec in notes_tags.get("records", []):
        uid = rec.get("user_id")
        raw_d = rec.get("date")
        if not uid or not raw_d:
            continue
        try:
            clean_dt = raw_d.replace("Z", "+00:00")
            dt_local = datetime.fromisoformat(clean_dt).astimezone(local_tz)
            day_str = dt_local.strftime("%Y-%m-%d")
            t = (rec.get("type") or "").upper()
            if t == "EKP":
                tags_by_user_day[(uid, day_str)]["ekp"] += 1
                tags_by_user_day[(uid, day_str)]["total"] += 1
            elif t == "TKP":
                tags_by_user_day[(uid, day_str)]["tkp"] += 1
                tags_by_user_day[(uid, day_str)]["total"] += 1
        except Exception:
            pass

    short_days_es = ["Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"]
    full_days_es = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"]
    short_months_es = ["", "Ene", "Feb", "Mar", "Abr", "May", "Jun", "Jul", "Ago", "Sep", "Oct", "Nov", "Dic"]
    user_day_calls_map = call_gaps.get("user_day_calls", {})

    # --- Consolidación por Comercial en el Orden Estricto Requerido ---
    commercial_rows = []
    tot_out_calls = 0
    tot_in_calls = 0
    tot_calls = 0
    tot_dur_sec = 0
    tot_live_kps = 0
    tot_ekp = 0
    tot_tkp = 0
    tot_all_kps = 0
    tot_emails = 0
    tot_opps_sales = 0
    tot_opps_purch = 0
    tot_opps = 0
    tot_tset = 0
    tot_tdone = 0

    for agent in COMMERCIAL_TEAM:
        uid = agent["id"]
        uact = activity_report.get(uid, {})

        is_part_time = uid in PART_TIME_USER_IDS
        goal_factor = 0.5 if is_part_time else 1.0
        a_goal_calls = int(round(DAILY_GOAL_CALLS * goal_factor))
        a_goal_kps = round(DAILY_GOAL_TOTAL_KPS * goal_factor, 1) if is_part_time else DAILY_GOAL_TOTAL_KPS
        a_goal_call_kps = int(round(DAILY_GOAL_CALL_KPS * goal_factor))
        a_goal_opps = round(DAILY_GOAL_OPPS * goal_factor, 1) if is_part_time else DAILY_GOAL_OPPS

        agent_days_off_set = {it["date"] for it in agent_days_off if it["user_id"] == uid}
        agent_days_off_in_period = [d for d in days_list if d in agent_days_off_set]
        # Días hábiles efectivos de este comercial (descontando fines de semana, festivos y sus días libres)
        agent_business_days = sum(
            1 for d_s in days_list
            if datetime.strptime(d_s, "%Y-%m-%d").weekday() < 5
            and d_s not in excluded_dates_set
            and d_s not in agent_days_off_set
        )

        a_target_calls = int(round(agent_business_days * a_goal_calls))
        a_target_kps = int(round(agent_business_days * a_goal_kps))
        a_target_call_kps = int(round(agent_business_days * a_goal_call_kps))
        a_target_opps = int(round(agent_business_days * a_goal_opps))

        out_c = uact.get("calls.outbound.all.count", 0) or 0
        in_c = uact.get("calls.inbound.all.count", 0) or 0
        c_total = out_c + in_c

        dur_out = uact.get("calls.outbound.all.sum_duration", 0) or 0
        dur_in = uact.get("calls.inbound.all.sum_duration", 0) or 0
        dur_total_sec = dur_out + dur_in
        dur_info = format_duration(dur_total_sec)

        live_kp = live_kp_by_user[uid]
        ekp = notes_tags["ekp_by_user"][uid]
        tkp = notes_tags["tkp_by_user"][uid]
        all_kps = live_kp + ekp + tkp

        emails_sent = uact.get("emails.sent.all.count", 0) or 0

        op_sales = opps_data["sales_by_user"][uid]
        op_purch = opps_data["purchase_by_user"][uid]
        op_total = op_sales + op_purch

        t_set = tasks_set[uid]
        t_done = tasks_done[uid]

        # Horas primera y última llamada
        fl_info = call_gaps["first_last"].get(uid, {})
        first_call_time = fl_info.get("first_call_time", "-")
        last_call_time = fl_info.get("last_call_time", "-")

        # Inactividad entre llamadas (descontando almuerzo y fuera de horario)
        user_gaps = call_gaps["by_user"].get(uid, [])
        gaps_count = len(user_gaps)
        gaps_total_min = round(sum(g["gap_minutes"] for g in user_gaps), 1)
        max_gap_min = max([g["gap_minutes"] for g in user_gaps], default=0)
        max_gap_human = f"{int(max_gap_min // 60)}h {int(max_gap_min % 60):02d}m" if max_gap_min >= 60 else f"{int(max_gap_min)} min" if max_gap_min > 0 else "-"

        # Desglose día a día para este comercial en el periodo
        user_daily_breakdown = []
        work_calls_sum = 0
        work_kps_sum = 0
        work_live_kp_sum = 0
        work_opps_sum = 0
        non_dayoff_out = 0
        non_dayoff_in = 0
        non_dayoff_dur = 0
        non_dayoff_lkp = 0
        non_dayoff_ekp = 0
        non_dayoff_tkp = 0
        non_dayoff_os = 0
        non_dayoff_op = 0
        for day_s in days_list:
            try:
                d_obj = datetime.strptime(day_s, "%Y-%m-%d").date()
            except Exception:
                continue

            is_weekend = d_obj.weekday() >= 5
            is_holiday = day_s in excluded_dates_set
            is_day_off = day_s in agent_days_off_set
            holiday_label = excluded_map.get(day_s, "") or agent_days_off_map.get((uid, day_s), "")
            is_excluded = is_weekend or is_holiday or is_day_off

            if is_day_off:
                ucalls_day = []
                c_out_d = c_in_d = c_tot_d = dur_s_d = 0
                l_kp_d = ekp_d = tkp_d = tot_kps_d = 0
                o_s_d = o_p_d = o_tot_d = 0
            else:
                ucalls_day = user_day_calls_map.get((uid, day_s), [])
                c_out_d = sum(1 for _, c in ucalls_day if c.get("direction") == "outbound")
                c_in_d = sum(1 for _, c in ucalls_day if c.get("direction") == "inbound")
                c_tot_d = len(ucalls_day)
                dur_s_d = sum(int(c.get("duration") or 0) for _, c in ucalls_day)
                l_kp_d = live_kp_by_user_day[(uid, day_s)]

                t_data_d = tags_by_user_day.get((uid, day_s), {"ekp": 0, "tkp": 0, "total": 0})
                ekp_d = t_data_d["ekp"]
                tkp_d = t_data_d["tkp"]
                tot_kps_d = l_kp_d + ekp_d + tkp_d

                o_data_d = opps_by_user_day.get((uid, day_s), {"sales": 0, "purchase": 0, "total": 0})
                o_s_d = o_data_d["sales"]
                o_p_d = o_data_d["purchase"]
                o_tot_d = o_data_d["total"]

                non_dayoff_out += c_out_d
                non_dayoff_in += c_in_d
                non_dayoff_dur += dur_s_d
                non_dayoff_lkp += l_kp_d
                non_dayoff_ekp += ekp_d
                non_dayoff_tkp += tkp_d
                non_dayoff_os += o_s_d
                non_dayoff_op += o_p_d

            if not is_excluded:
                work_calls_sum += c_tot_d
                work_kps_sum += tot_kps_d
                work_live_kp_sum += l_kp_d
                work_opps_sum += o_tot_d

            # Omitir fines de semana sin actividad para mantener la tabla diaria limpia
            if is_weekend and c_tot_d == 0 and tot_kps_d == 0 and o_tot_d == 0:
                continue

            eff_d = round(100.0 * l_kp_d / c_tot_d, 1) if c_tot_d else 0.0

            first_t_d = ucalls_day[0][0].strftime("%I:%M %p") if ucalls_day else "-"
            last_t_d = ucalls_day[-1][0].strftime("%I:%M %p") if ucalls_day else "-"

            m_c = c_tot_d >= a_goal_calls
            m_k = tot_kps_d >= a_goal_kps
            m_ck = l_kp_d >= a_goal_call_kps
            m_o = o_tot_d >= a_goal_opps

            if is_day_off:
                st_class = "muted"
                st_label = "Día Libre"
            else:
                st_class = "ok" if (m_c and m_k and m_o) else ("warning" if (m_c or m_k or m_o) else "danger")
                st_label = "Cumple Todo" if (m_c and m_k and m_o) else ("Parcial" if (m_c or m_k or m_o) else "Bajo Meta")

            user_daily_breakdown.append({
                "user_id": uid,
                "user_name": agent["name"],
                "date": day_s,
                "date_label": f"{short_days_es[d_obj.weekday()]} {d_obj.day}/{short_months_es[d_obj.month]}",
                "weekday": full_days_es[d_obj.weekday()],
                "weekday_short": short_days_es[d_obj.weekday()],
                "is_weekend": is_weekend,
                "is_holiday": is_holiday,
                "is_day_off": is_day_off,
                "holiday_label": holiday_label,
                "is_excluded": is_excluded,
                "calls_out": c_out_d,
                "calls_in": c_in_d,
                "calls_total": c_tot_d,
                "gross_dial_time": format_duration(dur_s_d),
                "first_call_time": first_t_d,
                "last_call_time": last_t_d,
                "live_kp": l_kp_d,
                "ekp": ekp_d,
                "tkp": tkp_d,
                "total_kps": tot_kps_d,
                "effectiveness": eff_d,
                "opps_sales": o_s_d,
                "opps_purchase": o_p_d,
                "opps_total": o_tot_d,
                "met_calls": m_c,
                "calls_pct": round(100.0 * c_tot_d / a_goal_calls, 1) if a_goal_calls else 0.0,
                "met_kps": m_k,
                "kps_pct": round(100.0 * tot_kps_d / a_goal_kps, 1) if a_goal_kps else 0.0,
                "met_call_kps": m_ck,
                "call_kps_pct": round(100.0 * l_kp_d / a_goal_call_kps, 1) if a_goal_call_kps else 0.0,
                "met_opps": m_o,
                "opps_pct": round(100.0 * o_tot_d / a_goal_opps, 1) if a_goal_opps else 0.0,
                "status_class": st_class,
                "status_label": st_label,
            })

        # Si el comercial tuvo al menos un día libre en el rango, usar estrictamente los totales sin sus días libres
        if agent_days_off_in_period:
            out_c = non_dayoff_out
            in_c = non_dayoff_in
            c_total = out_c + in_c
            dur_total_sec = non_dayoff_dur
            dur_info = format_duration(dur_total_sec)
            live_kp = non_dayoff_lkp
            ekp = non_dayoff_ekp
            tkp = non_dayoff_tkp
            all_kps = live_kp + ekp + tkp
            op_sales = non_dayoff_os
            op_purch = non_dayoff_op
            op_total = op_sales + op_purch

        # Promedios diarios individuales (excluyendo sábados, domingos, festivos y días libres del comercial)
        denom_days = max(1, agent_business_days)
        avg_calls_day = round(work_calls_sum / denom_days, 1) if agent_business_days > 0 else 0.0
        avg_kps_day = round(work_kps_sum / denom_days, 1) if agent_business_days > 0 else 0.0
        avg_call_kps_day = round(work_live_kp_sum / denom_days, 1) if agent_business_days > 0 else 0.0
        avg_opps_day = round(work_opps_sum / denom_days, 1) if agent_business_days > 0 else 0.0

        # Cumplimiento contra metas individuales del periodo (100% tiempo completo / 50% medio tiempo)
        calls_pct = round(100.0 * c_total / a_target_calls, 1) if a_target_calls else 0.0
        kps_pct = round(100.0 * all_kps / a_target_kps, 1) if a_target_kps else 0.0
        call_kps_pct = round(100.0 * live_kp / a_target_call_kps, 1) if a_target_call_kps else 0.0
        opps_pct = round(100.0 * op_total / a_target_opps, 1) if a_target_opps else 0.0

        met_calls = c_total >= a_target_calls if a_target_calls else True
        met_kps = all_kps >= a_target_kps if a_target_kps else True
        met_call_kps = live_kp >= a_target_call_kps if a_target_call_kps else True
        met_opps = op_total >= a_target_opps if a_target_opps else True

        # Estado global considerando llamadas, KPs y oportunidades
        if agent_business_days == 0 and agent_days_off_in_period:
            status_goal = "Día Libre"
            status_class = "muted"
        else:
            met_count = sum([met_calls, met_kps, met_opps])
            if met_calls and met_kps and met_opps and met_call_kps:
                status_goal = "Cumple Todo"
                status_class = "ok"
            elif met_count >= 1:
                status_goal = "Parcial"
                status_class = "warning"
            else:
                status_goal = "Bajo Meta"
                status_class = "danger"

        # Efectividad de llamada (Live KP / Llamadas Totales)
        eff_rate = round(100.0 * live_kp / c_total, 2) if c_total else 0.0

        # Totales acumulados equipo
        tot_out_calls += out_c
        tot_in_calls += in_c
        tot_calls += c_total
        tot_dur_sec += dur_total_sec
        tot_live_kps += live_kp
        tot_ekp += ekp
        tot_tkp += tkp
        tot_all_kps += all_kps
        tot_emails += emails_sent
        tot_opps_sales += op_sales
        tot_opps_purch += op_purch
        tot_opps += op_total
        tot_tset += t_set
        tot_tdone += t_done

        commercial_rows.append({
            "id": uid,
            "name": agent["name"],
            "email": agent["email"],
            "is_part_time": is_part_time,
            "agent_business_days": agent_business_days,
            "days_off_in_period": agent_days_off_in_period,
            "daily_goal_calls": a_goal_calls,
            "daily_goal_kps": a_goal_kps,
            "daily_goal_call_kps": a_goal_call_kps,
            "daily_goal_opps": a_goal_opps,
            "period_target_calls": a_target_calls,
            "period_target_kps": a_target_kps,
            "period_target_call_kps": a_target_call_kps,
            "period_target_opps": a_target_opps,
            "schedule_label": COMMERCIAL_SCHEDULES.get(uid, {}).get("schedule_label", "8:00 AM - 5:00 PM"),
            # Horarios de llamada y Checkpoints Mañana / Tarde
            "first_call_time": first_call_time,
            "last_call_time": last_call_time,
            "checkpoints": call_gaps.get("latest_by_user", {}).get(uid, {}),
            # Llamadas
            "calls_out": out_c,
            "calls_in": in_c,
            "calls_total": c_total,
            "gross_dial_time": dur_info,
            "live_kp": live_kp,
            "live_kp_verified": call_audits_by_user[uid]["VERIFICADO"],
            "live_kp_suspect": call_audits_by_user[uid]["SOSPECHOSO"],
            "live_kp_invalid": call_audits_by_user[uid]["INVALIDO"],
            # Inactividad entre llamadas
            "inactivity_count": gaps_count,
            "inactivity_total_min": gaps_total_min,
            "inactivity_max_human": max_gap_human,
            "inactivity_gaps": user_gaps,
            # KPIs Hashtags
            "ekp": ekp,
            "tkp": tkp,
            "ekp_verified": tag_audits_by_user_type[(uid, "EKP")],
            "tkp_verified": tag_audits_by_user_type[(uid, "TKP")],
            "total_kps": all_kps,
            "effectiveness": eff_rate,
            # Emails
            "emails_sent": emails_sent,
            # Oportunidades
            "opps_sales": op_sales,
            "opps_purchase": op_purch,
            "opps_total": op_total,
            # Tareas
            "tasks_set": t_set,
            "tasks_done": t_done,
            # Promedios diarios
            "avg_calls_day": avg_calls_day,
            "avg_kps_day": avg_kps_day,
            "avg_call_kps_day": avg_call_kps_day,
            "avg_opps_day": avg_opps_day,
            # Porcentajes de meta
            "calls_pct": calls_pct,
            "kps_pct": kps_pct,
            "call_kps_pct": call_kps_pct,
            "opps_pct": opps_pct,
            "met_calls": met_calls,
            "met_kps": met_kps,
            "met_call_kps": met_call_kps,
            "met_opps": met_opps,
            "status_goal": status_goal,
            "status_class": status_class,
            # Desglose diario detallado
            "daily_breakdown": user_daily_breakdown,
            # Detalle individual completo para el reporte interactivo del asesor
            "calls_list": call_gaps.get("calls_by_user", {}).get(uid, [])[:120],
            "kp_calls_list": [a for a in ai_call_audits if a.get("user_id") == uid],
            "kp_tags_list": [t for t in ai_tag_audits if t.get("user_id") == uid],
            "opportunities": [op for op in opps_data.get("list", []) if op.get("user_id") == uid],
            "discipline_records": [d for d in call_gaps.get("daily_records", []) if d.get("user_id") == uid],
        })

    # Resumen diario acumulado de todo el equipo día por día
    team_daily_breakdown = []
    for day_s in days_list:
        try:
            d_obj = datetime.strptime(day_s, "%Y-%m-%d").date()
        except Exception:
            continue

        day_agent_recs = []
        for c in commercial_rows:
            d_rec = next((r for r in c.get("daily_breakdown", []) if r["date"] == day_s), None)
            if d_rec:
                day_agent_recs.append(d_rec)

        d_c_out = sum(r["calls_out"] for r in day_agent_recs)
        d_c_in = sum(r["calls_in"] for r in day_agent_recs)
        d_c_tot = sum(r["calls_total"] for r in day_agent_recs)
        d_dur_s = sum(r["gross_dial_time"]["seconds"] for r in day_agent_recs)
        d_live_kp = sum(r["live_kp"] for r in day_agent_recs)
        d_ekp = sum(r["ekp"] for r in day_agent_recs)
        d_tkp = sum(r["tkp"] for r in day_agent_recs)
        d_tot_kps = sum(r["total_kps"] for r in day_agent_recs)
        d_opps_s = sum(r["opps_sales"] for r in day_agent_recs)
        d_opps_p = sum(r["opps_purchase"] for r in day_agent_recs)
        d_opps_tot = sum(r["opps_total"] for r in day_agent_recs)
        act_agents = sum(1 for r in day_agent_recs if r["calls_total"] > 0 or r["total_kps"] > 0 or r["opps_total"] > 0)

        team_daily_breakdown.append({
            "date": day_s,
            "date_label": f"{short_days_es[d_obj.weekday()]} {d_obj.day}/{short_months_es[d_obj.month]}",
            "weekday": full_days_es[d_obj.weekday()],
            "weekday_short": short_days_es[d_obj.weekday()],
            "is_weekend": d_obj.weekday() >= 5,
            "active_agents": act_agents,
            "calls_out": d_c_out,
            "calls_in": d_c_in,
            "calls_total": d_c_tot,
            "gross_dial_time": format_duration(d_dur_s),
            "live_kp": d_live_kp,
            "ekp": d_ekp,
            "tkp": d_tkp,
            "total_kps": d_tot_kps,
            "effectiveness": round(100.0 * d_live_kp / d_c_tot, 1) if d_c_tot else 0.0,
            "opps_sales": d_opps_s,
            "opps_purchase": d_opps_p,
            "opps_total": d_opps_tot,
            "avg_calls_per_agent": round(d_c_tot / max(1, act_agents), 1) if act_agents else 0.0,
            "avg_kps_per_agent": round(d_tot_kps / max(1, act_agents), 1) if act_agents else 0.0,
            "avg_opps_per_agent": round(d_opps_tot / max(1, act_agents), 1) if act_agents else 0.0,
            "agent_records": day_agent_recs,
        })

    # Mantenemos el orden predeterminado estricto de COMMERCIAL_TEAM solicitado por Hernán

    # Totales estrictamente en días hábiles (excluyendo sábados, domingos y festivos configurados)
    work_tot_calls = sum(
        d["calls_total"] for c in commercial_rows for d in c.get("daily_breakdown", []) if not d.get("is_excluded")
    )
    work_tot_kps = sum(
        d["total_kps"] for c in commercial_rows for d in c.get("daily_breakdown", []) if not d.get("is_excluded")
    )
    work_tot_opps = sum(
        d["opps_total"] for c in commercial_rows for d in c.get("daily_breakdown", []) if not d.get("is_excluded")
    )

    team_summary = {
        "agents_count": len(commercial_rows),
        "business_days": business_days,
        "daily_goal_calls": DAILY_GOAL_CALLS,
        "daily_goal_total_kps": DAILY_GOAL_TOTAL_KPS,
        "daily_goal_call_kps": DAILY_GOAL_CALL_KPS,
        "daily_goal_opps": DAILY_GOAL_OPPS,
        "period_target_calls_per_agent": period_target_calls,
        "period_target_kps_per_agent": period_target_kps,
        "period_target_call_kps_per_agent": period_target_call_kps,
        "period_target_opps_per_agent": period_target_opps,
        # Totales equipo
        "total_out_calls": tot_out_calls,
        "total_in_calls": tot_in_calls,
        "total_calls": tot_calls,
        "gross_dial_time": format_duration(tot_dur_sec),
        "total_live_kps": tot_live_kps,
        "total_ekp": tot_ekp,
        "total_tkp": tot_tkp,
        "total_all_kps": tot_all_kps,
        "total_emails": tot_emails,
        "total_opps_sales": tot_opps_sales,
        "total_opps_purchase": tot_opps_purch,
        "total_opps": tot_opps,
        "total_tasks_set": tot_tset,
        "total_tasks_done": tot_tdone,
        "team_effectiveness": round(100.0 * tot_live_kps / tot_calls, 2) if tot_calls else 0.0,
        # Inactividad / Alertas de Pausas >= 10 min (operativas sin almuerzo ni pausa tarde)
        "total_inactivity_alerts": len(call_gaps["all_gaps"]),
        "total_critical_alerts": len([g for g in call_gaps["all_gaps"] if g["severity"] == "Critical"]),
        "total_warning_alerts": len([g for g in call_gaps["all_gaps"] if g["severity"] == "Warning"]),
        "total_minor_alerts": len([g for g in call_gaps["all_gaps"] if g["severity"] == "Minor"]),
        # Auditoría IA
        "total_live_kp_verified": sum(1 for a in ai_call_audits if a.get("verdict") == "VERIFICADO"),
        "total_ekp_verified": sum(1 for a in ai_tag_audits if a.get("type") == "EKP" and a.get("verdict") == "VERIFICADO"),
        "total_tkp_verified": sum(1 for a in ai_tag_audits if a.get("type") == "TKP" and a.get("verdict") == "VERIFICADO"),
        # Promedios diarios del equipo y por comercial (excluyendo sábados, domingos y festivos)
        "avg_calls_day": round(work_tot_calls / max(1, business_days), 1),
        "avg_kps_day": round(work_tot_kps / max(1, business_days), 1),
        "avg_opps_day": round(work_tot_opps / max(1, business_days), 1),
        "avg_calls_per_agent_day": round(work_tot_calls / max(1, business_days * max(1, len(commercial_rows))), 1),
        "avg_kps_per_agent_day": round(work_tot_kps / max(1, business_days * max(1, len(commercial_rows))), 1),
        "avg_opps_per_agent_day": round(work_tot_opps / max(1, business_days * max(1, len(commercial_rows))), 1),
    }

    ai_summary = {
        "calls_total": len(ai_call_audits),
        "calls_verified": sum(1 for a in ai_call_audits if a.get("verdict") == "VERIFICADO"),
        "calls_suspect": sum(1 for a in ai_call_audits if a.get("verdict") == "SOSPECHOSO"),
        "calls_invalid": sum(1 for a in ai_call_audits if a.get("verdict") == "INVALIDO"),
        "tags_total": len(ai_tag_audits),
        "tags_verified": sum(1 for a in ai_tag_audits if a.get("verdict") == "VERIFICADO"),
        "tags_suspect": sum(1 for a in ai_tag_audits if a.get("verdict") == "SOSPECHOSO"),
        "tags_invalid": sum(1 for a in ai_tag_audits if a.get("verdict") == "INVALIDO"),
        "ekp_total": sum(1 for a in ai_tag_audits if a.get("type") == "EKP"),
        "ekp_verified": sum(1 for a in ai_tag_audits if a.get("type") == "EKP" and a.get("verdict") == "VERIFICADO"),
        "tkp_total": sum(1 for a in ai_tag_audits if a.get("type") == "TKP"),
        "tkp_verified": sum(1 for a in ai_tag_audits if a.get("type") == "TKP" and a.get("verdict") == "VERIFICADO"),
        "gemini_enabled": any(str(a.get("model_used", "")).startswith("Gemini") for a in (ai_call_audits + ai_tag_audits)),
    }

    order_map = {agent["id"]: i for i, agent in enumerate(COMMERCIAL_TEAM)}
    result = {
        "start_date": start_date,
        "end_date": end_date,
        "business_days": business_days,
        "excluded_dates": excluded_dates,
        "excluded_in_period": [it for it in excluded_dates if start_date <= it["date"] <= end_date],
        "agent_days_off": agent_days_off,
        "commercials": commercial_rows,
        "summary": team_summary,
        "tagged_records": notes_tags["records"],
        "opportunities_list": opps_data["list"],
        "inactivity_records": call_gaps["all_gaps"],
        "discipline_records": call_gaps.get("daily_records", []),
        "ai_call_audits": ai_call_audits,
        "ai_tag_audits": ai_tag_audits,
        "ai_summary": ai_summary,
        "team_daily_breakdown": team_daily_breakdown,
        "all_daily_breakdown": sorted(
            [d for c in commercial_rows for d in c.get("daily_breakdown", [])],
            key=lambda x: (-int(x["date"].replace("-", "")), order_map.get(x["user_id"], 99))
        ),
    }

    today_str = date.today().isoformat()
    # Cache por 30 dias para periodos pasados historicos; 5 minutos para el rango actual.
    # No guardar en cache si total_calls == 0 para evitar congelar fallos transitorios de red/SSL.
    if tot_calls > 0 or tot_all_kps > 0 or tot_opps > 0:
        cache_ttl = 86400 * 30 if end_date < today_str else 300
        if len(_DASHBOARD_CACHE) >= 2:
            _DASHBOARD_CACHE.clear()
        _DASHBOARD_CACHE[cache_key] = {
            "data": result,
            "expires_at": time.time() + cache_ttl
        }
        db.save_cached_dashboard(cache_key, result, cache_ttl)

    # Liberar memoria de estructuras intermedias
    import gc
    gc.collect()

    return result if include_all_commercials else _filter_dashboard_for_team(result, HERNAN_TEAM_IDS)
