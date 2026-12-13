import json
import math
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE_URL = "https://aurumgamma.cloud/gamma/data"
MAIN_URL = f"{BASE_URL}/gamma_levels.json"
PREV_URL = f"{BASE_URL}/gamma_levels_yesterday.json"
ODTE_URL = f"{BASE_URL}/odte_levels.json"

DATA_DIR = Path("data")
RAW_MAIN_DIR = DATA_DIR / "raw" / "main"
RAW_ODTE_DIR = DATA_DIR / "raw" / "odte"
COMPILED_DIR = DATA_DIR / "compiled"

BASIS_MAX_ABS = 60.0


def fetch_json(url: str):
    try:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "Mozilla/5.0 (compatible; GoldGEXArchiver/1.1)"},
        )
        with urllib.request.urlopen(req, timeout=25) as resp:
            return json.loads(resp.read().decode("utf-8-sig"))
    except Exception as e:
        print(f"[WARN] Failed to fetch {url}: {e}")
        return None


def num(v):
    return float(v) if isinstance(v, (int, float)) and math.isfinite(v) else None


def usable_basis(b):
    bv = num(b)
    if bv is None or abs(bv) > BASIS_MAX_ABS:
        return None
    return round(bv, 2)


def next_weekday_str(date_str: str) -> str:
    dt = datetime.strptime(date_str, "%Y-%m-%d").date() + timedelta(days=1)
    while dt.weekday() >= 5:  # Skip Sat/Sun
        dt += timedelta(days=1)
    return dt.isoformat()


def parse_iso_dt(ts: str):
    if not ts:
        return None
    try:
        return datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except Exception:
        return None


def is_newer_ts(new_ts: str, old_ts: str) -> bool:
    n_dt = parse_iso_dt(new_ts)
    o_dt = parse_iso_dt(old_ts)
    if n_dt and o_dt:
        return n_dt > o_dt
    if n_dt and not o_dt:
        return True
    return False


def save_json(path: Path, obj: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2) + "\n", encoding="utf-8")


def load_json_if_exists(path: Path):
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return None
    return None


def odte_matches_main(odte_data: dict, main_cme_date: str) -> bool:
    if not odte_data or odte_data.get("status") != "ok":
        return False
    if not odte_data.get("for_trade_date"):
        return False
    link_date = odte_data.get("main_levels_trade_date") or odte_data.get("oi_trade_date")
    return link_date == main_cme_date


def compile_session(session_date: str, main_data: dict, odte_data: dict | None) -> dict:
    main_cme_date = main_data.get("cme_trade_date") or main_data.get("oi_trade_date") or ""
    basis = usable_basis(main_data.get("basis_spread"))
    fut_settle = num(main_data.get("spot_price"))
    spot_close = round(fut_settle - basis, 2) if (fut_settle is not None and basis is not None) else fut_settle
    net_gex = num(main_data.get("total_net_gex"))
    iv = num(main_data.get("iv_used"))

    # Top positive & negative GEX strikes from top_gex_strikes / strikes
    top_pos_gex_strike = None
    top_neg_gex_strike = None
    pool = main_data.get("top_gex_strikes") or main_data.get("all_strikes") or main_data.get("strikes") or []
    valid_pool = [r for r in pool if num(r.get("strike")) is not None and num(r.get("netGex")) is not None]
    if valid_pool:
        pos_row = max(valid_pool, key=lambda r: num(r.get("netGex")))
        neg_row = min(valid_pool, key=lambda r: num(r.get("netGex")))
        if num(pos_row.get("netGex")) > 0:
            top_pos_gex_strike = num(pos_row.get("strike"))
        if num(neg_row.get("netGex")) < 0:
            top_neg_gex_strike = num(neg_row.get("strike"))

    has_odte = odte_matches_main(odte_data, main_cme_date)

    compiled = {
        "session_date": session_date,
        "archived_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "main_generated_at": main_data.get("generated_at", ""),
        "main_oi_update_time": main_data.get("oi_update_time", ""),
        "main_oi_report_type": main_data.get("oi_report_type", ""),
        "contract": main_data.get("contract", ""),
        "underlying": main_data.get("underlying_contract", "GC"),
        "main_trade_date": main_data.get("trade_date", main_cme_date),
        "cme_trade_date": main_cme_date,
        "expiry": main_data.get("expiry", ""),
        "dte_days": int(main_data["dte_days"]) if num(main_data.get("dte_days")) is not None else None,
        "iv_pct": round(iv * 100.0, 2) if iv is not None else None,
        "basis_spread": basis,
        "futures_settle": fut_settle,
        "spot_close": spot_close,
        "regime": main_data.get("gamma_regime") or main_data.get("regime") or "",
        "net_gex_m": round(net_gex / 1e6, 2) if net_gex is not None else None,
        "main_call_wall": num(main_data.get("call_wall")),
        "main_put_wall": num(main_data.get("put_wall")),
        "main_gamma_flip": num(main_data.get("zero_gamma_flip") or main_data.get("gamma_flip")),
        "main_high_oi": num(main_data.get("high_oi_strike")),
        "top_pos_gex_strike": top_pos_gex_strike,
        "top_neg_gex_strike": top_neg_gex_strike,
        "main_total_oi": int(main_data.get("contract_total_oi") or 0),
        "main_call_oi": int(main_data.get("contract_call_oi") or 0),
        "main_put_oi": int(main_data.get("contract_put_oi") or 0),
        "em_1d": num(main_data.get("expected_move_0dte")),
        "em_macro": num(main_data.get("macro_expected_move")),
        # 0DTE fields
        "odte_status": "ok" if has_odte else (odte_data.get("status") if odte_data else "unavailable"),
        "odte_generated_at": odte_data.get("generated_at", "") if has_odte else "",
        "odte_pub_utc": odte_data.get("publication_time_utc", "") if has_odte else "",
        "odte_oi_update_time": odte_data.get("oi_update_time", "") if has_odte else "",
        "odte_oi_report_type": odte_data.get("oi_report_type", "") if has_odte else "",
        "odte_for_date": odte_data.get("for_trade_date") if has_odte else None,
        "odte_contract": ((odte_data.get("series") or [{}])[0].get("contract")) if has_odte else None,
        "odte_expiry_utc": (((odte_data.get("series") or [{}])[0].get("expiry_time") or {}).get("utc")) if has_odte else None,
        "odte_basis": usable_basis(odte_data.get("basis_spread")) if has_odte else basis,
        "odte_call_wall": None,
        "odte_call_wall_oi": 0,
        "odte_call_wall_dropped": False,
        "odte_put_wall": None,
        "odte_put_wall_oi": 0,
        "odte_put_wall_dropped": False,
        "odte_gamma_flip": None,
        "odte_high_oi": None,
        "odte_high_oi_contracts": 0,
        "odte_straddle": None,
        "odte_range_low": None,
        "odte_range_high": None,
        "odte_total_oi": 0,
        "odte_traded_covered": False,
        "odte_traded_low": None,
        "odte_traded_high": None,
    }

    if has_odte:
        ocw = odte_data.get("call_wall") or {}
        opw = odte_data.get("put_wall") or {}
        ohoi = odte_data.get("high_oi_strike") or {}
        oer = odte_data.get("expected_range") or {}
        otc = odte_data.get("traded_check") or {}

        cw_dropped = bool(ocw.get("dropped"))
        pw_dropped = bool(opw.get("dropped"))

        compiled.update({
            "odte_call_wall": None if cw_dropped else num(ocw.get("strike")),
            "odte_call_wall_oi": int(ocw.get("oi") or 0),
            "odte_call_wall_dropped": cw_dropped,
            "odte_put_wall": None if pw_dropped else num(opw.get("strike")),
            "odte_put_wall_oi": int(opw.get("oi") or 0),
            "odte_put_wall_dropped": pw_dropped,
            "odte_gamma_flip": num(odte_data.get("zero_gamma_flip")),
            "odte_high_oi": num(ohoi.get("strike")),
            "odte_high_oi_contracts": int(ohoi.get("oi") or 0),
            "odte_straddle": num(oer.get("straddle")),
            "odte_range_low": num(oer.get("low")),
            "odte_range_high": num(oer.get("high")),
            "odte_total_oi": int(odte_data.get("total_oi") or 0),
            "odte_traded_covered": bool(otc.get("covered")),
            "odte_traded_low": num(otc.get("low")) if otc.get("covered") else None,
            "odte_traded_high": num(otc.get("high")) if otc.get("covered") else None,
        })

    return compiled


def merge_and_save_session(session_date: str, main_data: dict, odte_data: dict | None):
    session_file = COMPILED_DIR / f"{session_date}.json"
    existing = load_json_if_exists(session_file)
    candidate = compile_session(session_date, main_data, odte_data)

    if existing:
        # Preserve existing main fields if existing main_generated_at is strictly newer
        # or if existing is Final ("F") and candidate is Preliminary ("P") for same CME date
        keep_existing_main = False
        if existing.get("cme_trade_date") == candidate.get("cme_trade_date"):
            if existing.get("main_oi_report_type") == "F" and candidate.get("main_oi_report_type") == "P":
                keep_existing_main = True
            elif is_newer_ts(existing.get("main_generated_at", ""), candidate.get("main_generated_at", "")):
                keep_existing_main = True

        if keep_existing_main:
            for k in list(candidate.keys()):
                if not k.startswith("odte_"):
                    candidate[k] = existing.get(k)

        # Preserve existing 0DTE fields if existing is valid and candidate isn't (or existing is newer)
        keep_existing_odte = False
        if existing.get("odte_status") == "ok":
            if candidate.get("odte_status") != "ok":
                keep_existing_odte = True
            elif is_newer_ts(existing.get("odte_generated_at", ""), candidate.get("odte_generated_at", "")):
                keep_existing_odte = True

        if keep_existing_odte:
            for k in list(candidate.keys()):
                if k.startswith("odte_"):
                    candidate[k] = existing.get(k)

    save_json(session_file, candidate)


def main():
    main_data = fetch_json(MAIN_URL)
    prev_data = fetch_json(PREV_URL)
    odte_data = fetch_json(ODTE_URL)

    if not main_data:
        raise SystemExit("Main gamma_levels.json could not be fetched.")

    # 1. Save raw backups (only overwrite if generated_at is newer or file missing)
    for m in (prev_data, main_data):
        if m:
            m_date = m.get("cme_trade_date") or m.get("oi_trade_date")
            if m_date:
                raw_path = RAW_MAIN_DIR / f"{m_date}.json"
                old = load_json_if_exists(raw_path)
                if not old or is_newer_ts(m.get("generated_at", ""), old.get("generated_at", "")):
                    save_json(raw_path, m)

    if odte_data and odte_data.get("status") == "ok" and odte_data.get("for_trade_date"):
        raw_odte_path = RAW_ODTE_DIR / f"{odte_data['for_trade_date']}.json"
        old_odte = load_json_if_exists(raw_odte_path)
        if not old_odte or is_newer_ts(odte_data.get("generated_at", ""), old_odte.get("generated_at", "")):
            save_json(raw_odte_path, odte_data)

    # 2. Backfill previous session from gamma_levels_yesterday.json if applicable
    if prev_data:
        prev_cme_date = prev_data.get("cme_trade_date") or prev_data.get("oi_trade_date")
        if prev_cme_date:
            prev_session_date = next_weekday_str(prev_cme_date)
            cached_prev_odte = load_json_if_exists(RAW_ODTE_DIR / f"{prev_session_date}.json")
            merge_and_save_session(prev_session_date, prev_data, cached_prev_odte)

    # 3. Compile current/upcoming session
    main_cme_date = main_data.get("cme_trade_date") or main_data.get("oi_trade_date")
    if not main_cme_date:
        raise SystemExit("Missing cme_trade_date in gamma_levels.json")

    if odte_matches_main(odte_data, main_cme_date):
        session_date = odte_data["for_trade_date"]
        active_odte = odte_data
    else:
        session_date = next_weekday_str(main_cme_date)
        active_odte = load_json_if_exists(RAW_ODTE_DIR / f"{session_date}.json")

    merge_and_save_session(session_date, main_data, active_odte)

    # 4. Rebuild latest.json and dates.json (including publication timestamps for smart EA polling)
    COMPILED_DIR.mkdir(parents=True, exist_ok=True)
    all_dates = sorted(p.stem for p in COMPILED_DIR.glob("????-??-??.json"))
    if all_dates:
        latest_date = all_dates[-1]
        latest_obj = load_json_if_exists(COMPILED_DIR / f"{latest_date}.json")
        if latest_obj:
            save_json(COMPILED_DIR / "latest.json", latest_obj)
            save_json(
                COMPILED_DIR / "dates.json",
                {
                    "latest": latest_date,
                    "latest_main_generated_at": latest_obj.get("main_generated_at", ""),
                    "latest_oi_report_type": latest_obj.get("main_oi_report_type", ""),
                    "latest_odte_generated_at": latest_obj.get("odte_generated_at", ""),
                    "latest_odte_pub_utc": latest_obj.get("odte_pub_utc", ""),
                    "dates": all_dates,
                },
            )

    print(f"Archived session {session_date} | Total days: {len(all_dates)}")


if __name__ == "__main__":
    main()
