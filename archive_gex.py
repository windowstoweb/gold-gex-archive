import json
import math
import urllib.error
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
            headers={"User-Agent": "Mozilla/5.0 (compatible; GoldGEXArchiver/1.0)"},
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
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


def main():
    main_data = fetch_json(MAIN_URL)
    prev_data = fetch_json(PREV_URL)
    odte_data = fetch_json(ODTE_URL)

    if not main_data:
        raise SystemExit("Main gamma_levels.json could not be fetched.")

    # 1. Archive raw Main & Previous Main keyed by cme_trade_date / trade_date
    for m in (prev_data, main_data):
        if m:
            m_date = m.get("cme_trade_date") or m.get("trade_date")
            if m_date:
                save_json(RAW_MAIN_DIR / f"{m_date}.json", m)

    # 2. Archive raw 0DTE keyed by for_trade_date (only if status == ok)
    if odte_data and odte_data.get("status") == "ok" and odte_data.get("for_trade_date"):
        save_json(RAW_ODTE_DIR / f"{odte_data['for_trade_date']}.json", odte_data)

    # 3. Determine which trading session date this Main snapshot belongs to
    main_cme_date = main_data.get("cme_trade_date") or main_data.get("trade_date")
    if not main_cme_date:
        raise SystemExit("Missing trade_date in main gamma_levels.json")

    odte_matches_main = bool(
        odte_data
        and odte_data.get("status") == "ok"
        and odte_data.get("for_trade_date")
        and odte_data.get("oi_trade_date") == main_cme_date
    )

    if odte_matches_main:
        session_date = odte_data["for_trade_date"]
    else:
        session_date = next_weekday_str(main_cme_date)
        # Check if we already archived a valid 0DTE file for this session_date
        cached_odte = load_json_if_exists(RAW_ODTE_DIR / f"{session_date}.json")
        if cached_odte and cached_odte.get("oi_trade_date") == main_cme_date:
            odte_data = cached_odte
            odte_matches_main = True

    # 4. Build clean, flat MT5-friendly snapshot
    basis = usable_basis(main_data.get("basis_spread"))
    fut_settle = num(main_data.get("spot_price"))
    spot_close = round(fut_settle - basis, 2) if (fut_settle is not None and basis is not None) else fut_settle
    net_gex = num(main_data.get("total_net_gex"))
    iv = num(main_data.get("iv_used"))

    compiled = {
        "session_date": session_date,
        "updated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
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
        "main_total_oi": int(main_data.get("contract_total_oi") or 0),
        "main_call_oi": int(main_data.get("contract_call_oi") or 0),
        "main_put_oi": int(main_data.get("contract_put_oi") or 0),
        "em_1d": num(main_data.get("expected_move_0dte")),
        "em_macro": num(main_data.get("macro_expected_move")),
        # 0DTE fields
        "odte_status": "ok" if odte_matches_main else (odte_data.get("status") if odte_data else "unavailable"),
        "odte_for_date": odte_data.get("for_trade_date") if odte_matches_main else None,
        "odte_contract": ((odte_data.get("series") or [{}])[0].get("contract")) if odte_matches_main else None,
        "odte_basis": usable_basis(odte_data.get("basis_spread")) if odte_matches_main else basis,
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
    }

    if odte_matches_main:
        ocw = odte_data.get("call_wall") or {}
        opw = odte_data.get("put_wall") or {}
        ohoi = odte_data.get("high_oi_strike") or {}
        oer = odte_data.get("expected_range") or {}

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
        })

    # Avoid overwriting an already-good 0DTE snapshot if current fetch has no 0DTE yet
    session_file = COMPILED_DIR / f"{session_date}.json"
    existing = load_json_if_exists(session_file)
    if existing and existing.get("odte_status") == "ok" and compiled["odte_status"] != "ok":
        for k in list(compiled.keys()):
            if k.startswith("odte_"):
                compiled[k] = existing.get(k)

    save_json(session_file, compiled)

    # 5. Rebuild dates.json and latest.json
    COMPILED_DIR.mkdir(parents=True, exist_ok=True)
    all_dates = sorted(
        p.stem for p in COMPILED_DIR.glob("????-??-??.json")
    )
    if all_dates:
        latest_date = all_dates[-1]
        latest_obj = load_json_if_exists(COMPILED_DIR / f"{latest_date}.json")
        if latest_obj:
            save_json(COMPILED_DIR / "latest.json", latest_obj)
        save_json(COMPILED_DIR / "dates.json", {"latest": latest_date, "dates": all_dates})

    print(f"Archived session {session_date} (total archived days: {len(all_dates)})")


if __name__ == "__main__":
    main()
