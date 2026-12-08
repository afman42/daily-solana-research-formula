#!/usr/bin/env python3
"""Offline, deterministic execution of FORMULA.md; Python standard library only."""

import argparse
import copy
import datetime as dt
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
PARAMS = {
    "max_source_age_s": 300, "min_price_points": 25, "min_history_days": 30,
    "max_price_disagreement_pct": 1.0, "min_liquidity_usd": 50000,
    "min_age_hours": 72, "max_top10_pct": 60, "move_pct": 4.0,
    "volume_ratio": 1.5, "token_volume_usd": 100000, "min_buyers": 50,
    "chain_confirm_ratio": 1.3, "breadth_ratio": 0.6,
    "activity_tx_ratio": 1.8, "activity_wallet_ratio": 1.5, "signer_ratio": 1.3,
    "persistence_windows": 3, "max_chain_bot_pct": 50, "whale_usd": 250000,
    "exchange_netflow_usd": 200000, "social_z": 2.0, "social_mentions": 100,
    "social_authors": 40, "max_social_bot_pct": 40, "social_sources": 2,
    "social_move_pct": 2.0, "funding_abs_pct": 0.03, "min_oi_usd": 20000000,
    "oi_change_pct": 10, "max_basis_pct": 0.5, "derivative_venues": 2,
    "quiet_volume_ratio": 0.6, "quiet_rv_pct": 1.0, "quiet_multiplier": 1.5,
    "violent_move_pct": 8.0, "violent_rv_pct": 5.0, "depeg_pct": 1.0,
    "base_score": 60, "confirmation_points": 10, "normal_min_score": 70,
    "stressed_min_score": 80, "cooldown_s": 21600, "escalation_wait_s": 1800,
    "escalation_strength_ratio": 1.5, "escalation_score_delta": 20,
    "normal_alert_cap": 8, "quiet_alert_cap": 3, "violent_alert_cap": 5,
    "quiet_start_hour": 22, "quiet_end_hour": 7, "weekly_horizon_hours": 6,
    "weekly_target_move_pct": 2.0, "weekly_adverse_pct": 2.0,
    "weekly_min_settled": 20, "weekly_max_false_positive": 0.35,
    "weekly_social_step": 0.5,
}
CHECKS = (
    "06:55 UTC — Snapshot integrity",
    "06:57 UTC — Regime and tradability",
    "06:59 UTC — Price and participation",
    "07:00 UTC — On-chain participation",
    "07:01 UTC — Economic whale flows",
    "07:02 UTC — Social divergence with corroboration",
    "07:03 UTC — Derivatives and evidence digest",
    "07:05 UTC — Rank, route, deduplicate and grade",
)
SOURCES = {"birdeye", "jupiter", "helius", "solana_rpc", "santiment",
           "lunarcrush", "drift", "second_venue"}
SOL_MINT = "So11111111111111111111111111111111111111112"


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def load_sample():
    return json.loads((ROOT / "data" / "sample_day.json").read_text(encoding="utf-8"))


def ledger_matches():
    text = (ROOT / "FORMULA.md").read_text(encoding="utf-8")
    rows = re.findall(r"^\| ([a-z][a-z0-9_]+) \| ([0-9.]+) \|$", text, re.M)
    return len(rows) == len(PARAMS) and {k: float(v) for k, v in rows} == PARAMS


def valid_date(value):
    try:
        if dt.date.fromisoformat(value).isoformat() != value:
            raise ValueError
    except (ValueError, TypeError):
        raise argparse.ArgumentTypeError("date must be YYYY-MM-DD") from None
    return value


def validate(data):
    """Validate the required adapter contract before any scoring, failing closed."""
    errors = []

    def require(condition, message):
        if not condition:
            errors.append(message)

    def number(obj, key, minimum=None, maximum=None):
        value = obj[key]
        if type(value) not in (int, float) or not math.isfinite(value):
            raise ValueError("nonfinite or nonnumeric " + key)
        require(minimum is None or value >= minimum, "below minimum: " + key)
        require(maximum is None or value <= maximum, "above maximum: " + key)
        return value

    def count(obj, key):
        value = number(obj, key, 0)
        require(type(value) is int, "counter must be integer: " + key)

    def boolean(obj, key):
        require(type(obj[key]) is bool, "boolean required: " + key)

    try:
        valid_date(data["date"])
        stamp = dt.datetime.fromisoformat(data["as_of"])
        require(stamp.utcoffset() == dt.timedelta(0), "as_of must be UTC")
        require(stamp.date().isoformat() == data["date"], "snapshot date mismatch")
        require(stamp.hour == 6 and stamp.minute == 55, "snapshot must be at 06:55 UTC")
        require(set(data["source_age_s"]) == SOURCES, "required source coverage")
        for source in sorted(SOURCES):
            number(data["source_age_s"], source, 0, PARAMS["max_source_age_s"])
        count(data, "history_days")
        require(data["history_days"] >= PARAMS["min_history_days"], "insufficient history")
        require(len(data["sol_prices"]) == PARAMS["min_price_points"], "need 25 hourly closes")
        for price in data["sol_prices"]:
            require(type(price) in (int, float) and math.isfinite(price) and price > 0,
                    "invalid SOL hourly price")
        # Do not index an empty/malformed series later while constructing a health event.
        if errors:
            return sorted(set(errors))
        require(number(data, "sol_volume_ratio", 0) > 0, "zero volume ratio")
        number(data, "stablecoin_depeg_pct", 0)
        mints = set()
        require(bool(data["tokens"]), "empty watchlist")
        for token in data["tokens"]:
            require(isinstance(token["mint"], str) and bool(token["mint"]), "invalid mint")
            require(isinstance(token["symbol"], str), "invalid symbol")
            require(token["mint"] not in mints, "duplicate mint")
            mints.add(token["mint"])
            for key in ("price_start", "price_end", "reference_price", "volume_ratio"):
                require(number(token, key, 0) > 0, "zero " + key)
            for key in ("volume_usd", "liquidity_usd", "age_hours"):
                number(token, key, 0)
            number(token, "top10_pct", 0, 100)
            count(token, "buyers")
            for key in ("mint_authority", "freeze_authority", "transferable"):
                boolean(token, key)
            for key in ("tx_ratio", "new_wallet_ratio", "signer_ratio"):
                require(number(token["chain"], key, 0) > 0, "zero chain ratio")
            count(token["chain"], "persistence_windows")
            number(token["chain"], "bot_pct", 0, 100)
            number(token["social"], "z")
            for key in ("mentions", "authors", "sources"):
                count(token["social"], key)
            number(token["social"], "bot_pct", 0, 100)
            for key in ("funding_pct", "basis_pct", "oi_change_pct"):
                number(token["derivatives"], key)
            number(token["derivatives"], "oi_usd", 0)
            count(token["derivatives"], "venues")
        require(SOL_MINT in mints, "missing SOL")
        sol = next(t for t in data["tokens"] if t["mint"] == SOL_MINT)
        require(sol["price_start"] == data["sol_prices"][0] and
                sol["price_end"] == data["sol_prices"][-1], "SOL series mismatch")
        require(sol["volume_ratio"] == data["sol_volume_ratio"], "SOL volume mismatch")
        ids = set()
        for transfer in data["whale_transfers"]:
            require(isinstance(transfer["id"], str), "transfer ID must be string")
            require(transfer["id"] not in ids, "duplicate transfer ID")
            ids.add(transfer["id"])
            require(transfer["mint"] in mints, "unknown transfer mint")
            number(transfer, "usd", 0)
            number(transfer, "exchange_netflow_usd")
            for key in ("finalized", "internal", "exchange_known"):
                boolean(transfer, key)
        ids = set()
        for outcome in data["weekly_outcomes"]:
            require(outcome["id"] not in ids, "duplicate weekly alert ID")
            ids.add(outcome["id"])
            boolean(outcome, "complete")
            require(outcome["direction"] in ("up", "down", "attention"), "weekly direction")
            require(bool(outcome["path_pct"]), "missing weekly path")
            for value in outcome["path_pct"]:
                require(type(value) in (int, float) and math.isfinite(value), "weekly price")
    except (KeyError, TypeError, ValueError, StopIteration, argparse.ArgumentTypeError) as exc:
        errors.append("invalid snapshot: " + str(exc))
    return sorted(set(errors))


def move(token):
    return 100 * (token["price_end"] - token["price_start"]) / token["price_start"]


def regime_for(data):
    prices = data["sol_prices"]
    change = 100 * (prices[-1] - prices[0]) / prices[0]
    rv = 100 * math.sqrt(sum(math.log(b / a) ** 2 for a, b in zip(prices, prices[1:])))
    if (abs(change) >= PARAMS["violent_move_pct"] or rv >= PARAMS["violent_rv_pct"] or
            data["stablecoin_depeg_pct"] >= PARAMS["depeg_pct"]):
        name = "violent"
    elif data["sol_volume_ratio"] <= PARAMS["quiet_volume_ratio"] and rv <= PARAMS["quiet_rv_pct"]:
        name = "quiet"
    else:
        name = "normal"
    return name, change, rv


def gate_reasons(token):
    reasons = []
    for key, threshold in (("liquidity_usd", "min_liquidity_usd"),
                           ("age_hours", "min_age_hours"),
                           ("volume_usd", "token_volume_usd"), ("buyers", "min_buyers")):
        if token[key] < PARAMS[threshold]:
            reasons.append(key + " below " + str(PARAMS[threshold]))
    if token["top10_pct"] > PARAMS["max_top10_pct"]:
        reasons.append("owner concentration")
    if token["mint_authority"] or token["freeze_authority"] or not token["transferable"]:
        reasons.append("unsafe mint authorities/transferability")
    disagreement = 100 * abs(token["price_end"] / token["reference_price"] - 1)
    if disagreement > PARAMS["max_price_disagreement_pct"]:
        reasons.append("price disagreement")
    return reasons


class AlertLedger:
    """In-memory seen set plus timestamps, strength and score for cooldown/escalation."""

    def __init__(self):
        self.seen = set()
        self.last = {}
        self.sent_by_day = {}

    def reserve(self, candidate, now):
        key = (candidate["family"], candidate["mint"])
        previous = self.last.get(key)
        status = "raised"
        if key in self.seen:
            elapsed = now - previous["time"]
            if elapsed < 0:
                return "suppressed_out_of_order"
            if elapsed < PARAMS["cooldown_s"]:
                stronger = (candidate["strength"] >= previous["strength"] * PARAMS["escalation_strength_ratio"] or
                            candidate["score"] >= previous["score"] + PARAMS["escalation_score_delta"])
                if elapsed < PARAMS["escalation_wait_s"] or not stronger:
                    return "suppressed_cooldown"
                status = "escalated"
        self.seen.add(key)
        self.last[key] = {"time": now, "strength": candidate["strength"], "score": candidate["score"]}
        return status


def grade_week(outcomes):
    hits = 0
    settled = 0
    for outcome in outcomes:
        if not outcome["complete"]:
            continue
        settled += 1
        for value in outcome["path_pct"]:
            adjusted = abs(value) if outcome["direction"] == "attention" else value * (
                -1 if outcome["direction"] == "down" else 1)
            if adjusted >= PARAMS["weekly_target_move_pct"]:
                hits += 1
                break
            if adjusted <= -PARAMS["weekly_adverse_pct"]:
                break
    failures = settled - hits
    false_positive = failures / settled if settled else None
    if settled < PARAMS["weekly_min_settled"]:
        rule = "Keep thresholds: insufficient evidence (<20 settled alerts)."
    elif false_positive > PARAMS["weekly_max_false_positive"]:
        proposed = PARAMS["social_z"] + PARAMS["weekly_social_step"]
        rule = f"Next week shadow-only: social_z {PARAMS['social_z']:.1f} -> {proposed:.1f}; today's ledger unchanged."
    else:
        rule = "Keep thresholds: false-positive rate within budget."
    return {"settled": settled, "pending": len(outcomes) - settled, "hits": hits,
            "failures": failures, "hit_rate": hits / settled if settled else None,
            "false_positive_rate": false_positive, "rule_change": rule}


def evaluate(data, ledger=None):
    ledger = AlertLedger() if ledger is None else ledger
    checks = []
    events = []
    candidates = []
    errors = validate(data)
    if errors:
        return {"regime": "unavailable", "checks": [{"check": CHECKS[0], "status": "FAIL"}],
                "health": errors, "events": [], "alerts": [], "digest": "Unavailable snapshot."}
    snapshot_hash = hashlib.sha256(canonical(data).encode()).hexdigest()
    checks.append({"check": CHECKS[0], "status": "PASS"})
    regime, sol_change, rv = regime_for(data)
    factor = PARAMS["quiet_multiplier"] if regime == "quiet" else 1
    score_floor = PARAMS["normal_min_score"] if regime == "normal" else PARAMS["stressed_min_score"]
    eligible = []
    for token in data["tokens"]:
        reasons = gate_reasons(token)
        if reasons:
            events.append({"family": "tradability", "mint": token["mint"], "symbol": token["symbol"],
                           "status": "filtered_noise", "reason": "; ".join(reasons)})
        else:
            eligible.append(token)
    checks.append({"check": CHECKS[1], "status": "PASS", "eligible": len(eligible)})

    def consider(family, token, evidence_id, trigger, hard_gate, confirmations, strength, direction, reason, evidence):
        event = {"family": family, "mint": token["mint"], "symbol": token["symbol"],
                 "evidence_id": evidence_id, "direction": direction, "strength": strength,
                 "confirmations": confirmations, "evidence": evidence}
        event["score"] = min(100, PARAMS["base_score"] + PARAMS["confirmation_points"] * sum(confirmations.values()))
        if not trigger:
            event.update(status="below_trigger", reason=reason)
        elif not hard_gate:
            event.update(status="filtered_noise", reason=reason)
        elif not any(confirmations.values()) or event["score"] < score_floor or (
                regime == "violent" and sum(confirmations.values()) < 2):
            event.update(status="filtered_noise", reason="confirmation/score floor")
        else:
            event.update(status="candidate", reason="all gates passed")
            candidates.append(event)
        events.append(event)

    for token in eligible:
        change = move(token)
        direction = "up" if change >= 0 else "down"
        breadth = sum((move(t) >= 0) == (change >= 0) for t in eligible) / len(eligible)
        consider("market", token, "price:" + token["mint"], abs(change) >= PARAMS["move_pct"] * factor,
                 token["volume_ratio"] >= PARAMS["volume_ratio"],
                 {"cross_feed": True, "chain": token["chain"]["tx_ratio"] >= PARAMS["chain_confirm_ratio"],
                  "breadth": breadth >= PARAMS["breadth_ratio"]}, abs(change), direction,
                 "move below threshold or volume below 1.5x",
                 {"move_pct": change, "volume_ratio": token["volume_ratio"], "breadth": breadth,
                  "primary": token["price_end"], "reference": token["reference_price"]})
    checks.append({"check": CHECKS[2], "status": "PASS"})

    for token in eligible:
        chain = token["chain"]
        persistent = chain["persistence_windows"] >= PARAMS["persistence_windows"]
        consider("activity", token, "chain:" + token["mint"],
                 chain["tx_ratio"] >= PARAMS["activity_tx_ratio"] * factor and
                 chain["new_wallet_ratio"] >= PARAMS["activity_wallet_ratio"] * factor,
                 persistent and chain["bot_pct"] <= PARAMS["max_chain_bot_pct"],
                 {"signers": chain["signer_ratio"] >= PARAMS["signer_ratio"],
                  "volume": token["volume_ratio"] >= PARAMS["volume_ratio"], "persistence": persistent},
                 chain["tx_ratio"], "attention", "activity trigger/persistence/bot gate", dict(chain))
    checks.append({"check": CHECKS[3], "status": "PASS"})

    token_map = {t["mint"]: t for t in eligible}
    for transfer in data["whale_transfers"]:
        token = token_map.get(transfer["mint"])
        if token is None:
            continue  # Stage two already records the mint's hard rejection.
        consider("whale", token, transfer["id"], transfer["usd"] >= PARAMS["whale_usd"] * factor,
                 transfer["finalized"] and not transfer["internal"] and transfer["exchange_known"],
                 {"known_exchange": transfer["exchange_known"],
                  "netflow": abs(transfer["exchange_netflow_usd"]) >= PARAMS["exchange_netflow_usd"] * factor,
                  "volume": token["volume_ratio"] >= PARAMS["volume_ratio"]}, transfer["usd"],
                 "exchange_inflow" if transfer["exchange_netflow_usd"] >= 0 else "exchange_outflow",
                 "whale size/finality/internal/unknown-exchange gate", dict(transfer))
    checks.append({"check": CHECKS[4], "status": "PASS"})

    for token in eligible:
        social = token["social"]
        market_confirm = abs(move(token)) >= PARAMS["social_move_pct"] and token["volume_ratio"] >= PARAMS["volume_ratio"]
        chain_confirm = token["chain"]["tx_ratio"] >= PARAMS["chain_confirm_ratio"]
        consider("social", token, "social:" + token["mint"],
                 social["z"] >= PARAMS["social_z"] * factor and social["mentions"] >= PARAMS["social_mentions"] * factor,
                 social["sources"] >= PARAMS["social_sources"] and social["bot_pct"] <= PARAMS["max_social_bot_pct"] and
                 (market_confirm or chain_confirm),
                 {"authors": social["authors"] >= PARAMS["social_authors"], "market": market_confirm, "chain": chain_confirm},
                 social["z"], "attention", "social z/mentions/provider/bot/corroboration gate", dict(social))
    checks.append({"check": CHECKS[5], "status": "PASS"})

    for token in eligible:
        deriv = token["derivatives"]
        basis_ok = abs(deriv["basis_pct"]) <= PARAMS["max_basis_pct"]
        venues_ok = deriv["venues"] >= PARAMS["derivative_venues"]
        consider("derivatives", token, "funding:" + token["mint"],
                 abs(deriv["funding_pct"]) >= PARAMS["funding_abs_pct"] * factor and
                 deriv["oi_usd"] >= PARAMS["min_oi_usd"] and deriv["oi_change_pct"] >= PARAMS["oi_change_pct"] * factor,
                 basis_ok and venues_ok,
                 {"basis": basis_ok, "venues": venues_ok, "volume": token["volume_ratio"] >= PARAMS["volume_ratio"]},
                 abs(deriv["funding_pct"]), "crowded_longs" if deriv["funding_pct"] >= 0 else "crowded_shorts",
                 "funding/OI/basis/venue gate", dict(deriv))
    digest = "Evidence-only digest: " + (", ".join(sorted(c["evidence_id"] for c in candidates)) or "no actionable evidence") + "."
    checks.append({"check": CHECKS[6], "status": "PASS"})

    route_time = dt.datetime.fromisoformat(data["as_of"]).replace(hour=7, minute=5, second=0, microsecond=0)
    now = int(route_time.timestamp())
    cap = PARAMS[regime + "_alert_cap"]
    day = route_time.date().isoformat()
    alerts = []
    for candidate in sorted(candidates, key=lambda c: (-c["score"], c["family"], c["mint"], c["evidence_id"])):
        quiet_hours = route_time.hour >= PARAMS["quiet_start_hour"] or route_time.hour < PARAMS["quiet_end_hour"]
        if quiet_hours and not (regime == "violent" and candidate["score"] >= PARAMS["stressed_min_score"]):
            candidate.update(status="queued_quiet_hours", reason="external delivery deferred")
            continue
        if ledger.sent_by_day.get(day, 0) >= cap:
            candidate.update(status="suppressed_cap", reason="daily alert cap")
            continue
        status = ledger.reserve(candidate, now)
        candidate["status"] = status
        if status in ("raised", "escalated"):
            ledger.sent_by_day[day] = ledger.sent_by_day.get(day, 0) + 1
            alert = copy.deepcopy(candidate)
            alert.update(snapshot_hash=snapshot_hash, time=route_time.isoformat(),
                         routes=["local_jsonl", "telegram_bot", "discord_webhook"], delivery="offline_intent")
            alert["alert_id"] = hashlib.sha256(canonical([snapshot_hash, candidate["family"], candidate["mint"], now, status]).encode()).hexdigest()
            alerts.append(alert)
    checks.append({"check": CHECKS[7], "status": "PASS"})
    return {"regime": regime, "sol_move_pct": sol_change, "realized_volatility_pct": rv,
            "snapshot_hash": snapshot_hash, "checks": checks, "health": [], "events": events,
            "alerts": alerts, "digest": digest, "weekly": grade_week(data["weekly_outcomes"])}


def render(data, date_label=None):
    result = evaluate(data)
    lines = [f"# Daily Solana research — {date_label or data['date']}", "",
             f"Snapshot date: {data['date']} (date override changes the report label only).",
             f"Regime: **{result['regime']}**. Offline replay; destinations are intentions.", "", "## Checks", ""]
    lines.extend(f"{i}. {c['check']} — {c['status']}" for i, c in enumerate(result["checks"], 1))
    if result["health"]:
        lines.extend(["", "## Health", "", *result["health"]])
    else:
        lines.extend(["", f"SOL move: {result['sol_move_pct']:.3f}%; realized volatility: {result['realized_volatility_pct']:.3f}%.",
                      "", "## Alerts", ""])
        lines.extend(f"- {a['symbol']} / {a['family']} / {a['direction']}: score {a['score']}, {a['status']}." for a in result["alerts"])
        if not result["alerts"]:
            lines.append("No actionable alerts.")
        lines.extend(["", "## Filter and suppression audit", ""])
        lines.extend(f"- {e['symbol']} / {e['family']}: {e['status']} — {e['reason']}." for e in result["events"]
                     if e["status"] not in ("raised", "escalated", "below_trigger"))
        week = result["weekly"]
        hit = "n/a" if week["hit_rate"] is None else f"{week['hit_rate']:.1%}"
        fp = "n/a" if week["false_positive_rate"] is None else f"{week['false_positive_rate']:.1%}"
        lines.extend(["", "## Digest", "", result["digest"], "", "## Weekly self-grade", "",
                      f"Settled: {week['settled']}; hits: {week['hits']}; failures: {week['failures']}; pending: {week['pending']}.",
                      f"Hit rate: {hit}; false-positive rate: {fp}.", week["rule_change"]])
    lines.extend(["", "## JSON action log", "", json.dumps(result, indent=2, sort_keys=True, allow_nan=False)])
    return "\n".join(lines) + "\n"


def write_entry():
    source = ROOT / "FORMULA.md"
    try:
        content = source.read_bytes()
    except OSError as exc:
        raise OSError(f"cannot read FORMULA.md at {source}: {exc}") from exc
    output_dir = Path(os.environ.get("MAKEFUN_OUTPUT_DIR", "/output"))
    os.makedirs(output_dir, exist_ok=True)
    (output_dir / "entry.txt").write_bytes(content)


def self_check():
    checks = []
    try:
        data = load_sample()
        checks.append(("formula thresholds match constants", ledger_matches()))
        checks.append(("sample loads and validates", not validate(data)))
        first = evaluate(data)
        checks.append(("eight checks run in document order", [c["check"] for c in first["checks"]] == list(CHECKS)))
        checks.append(("two runs are byte-identical", render(data) == render(data)))
        ledger = AlertLedger()
        initial = evaluate(data, ledger)
        repeat = evaluate(data, ledger)
        keys = [(a["family"], a["mint"]) for a in initial["alerts"]]
        checks.append(("alerts deduplicated within cooldown", bool(keys) and len(keys) == len(set(keys)) and not repeat["alerts"]))
        checks.append(("sample demonstrates alerts and filtered noise", bool(first["alerts"]) and any(
            e["status"] == "filtered_noise" for e in first["events"])))
        probe = {"family": "market", "mint": SOL_MINT, "strength": 4, "score": 80}
        boundary_ledger = AlertLedger()
        checks.append(("cooldown boundary and escalation timing", (
            boundary_ledger.reserve(probe, 100000) == "raised" and
            boundary_ledger.reserve(dict(probe, strength=6), 101799) == "suppressed_cooldown" and
            boundary_ledger.reserve(dict(probe, strength=6), 101800) == "escalated" and
            boundary_ledger.reserve(dict(probe, strength=6), 123399) == "suppressed_cooldown" and
            boundary_ledger.reserve(dict(probe, strength=6), 123400) == "raised")))
        malformed = copy.deepcopy(data)
        malformed["sol_prices"] = []
        rejected = evaluate(malformed)
        checks.append(("empty price series fails closed without crashing", bool(rejected["health"]) and not rejected["alerts"]))
        with tempfile.TemporaryDirectory() as output_dir:
            env = dict(os.environ, MAKEFUN_OUTPUT_DIR=output_dir)
            run = subprocess.run([sys.executable, str(ROOT / "main.py")],
                                 cwd=output_dir, env=env, capture_output=True, check=False)
            entry = Path(output_dir) / "entry.txt"
            checks.append(("entry.txt is written and byte-identical to FORMULA.md",
                           run.returncode == 0 and entry.is_file() and
                           entry.read_bytes() == (ROOT / "FORMULA.md").read_bytes()))
    except (OSError, ValueError, TypeError, KeyError) as exc:
        checks.append(("self-check exception: " + str(exc), False))
    for name, passed in checks:
        print(("PASS" if passed else "FAIL") + " " + name)
    return 0 if checks and all(passed for _, passed in checks) else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--check", action="store_true", help="verify the formula, fixture and determinism")
    group.add_argument("--list", action="store_true", help="list the eight daily checks")
    parser.add_argument("--date", type=valid_date, help="YYYY-MM-DD report label; never changes event time")
    args = parser.parse_args(argv)
    if args.check:
        return self_check()
    if args.list:
        print("\n".join(CHECKS))
        return 0
    try:
        write_entry()
    except OSError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(render(load_sample(), args.date), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
