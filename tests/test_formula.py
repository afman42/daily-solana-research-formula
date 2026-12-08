"""Independent boundary and replay tests; no network, clock or third-party packages."""

import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import main as formula


class FormulaTests(unittest.TestCase):
    def setUp(self):
        self.data = formula.load_sample()
        self.sol = self.data["tokens"][0]

    def event(self, family, data=None, symbol="SOL"):
        result = formula.evaluate(self.data if data is None else data)
        return next(e for e in result["events"] if e["family"] == family and e["symbol"] == symbol)

    def candidate(self, strength=4, score=80):
        return {"family": "market", "mint": "test-mint", "strength": strength, "score": score}

    def run_cli(self, *args, output_dir=None):
        if output_dir is None:
            with tempfile.TemporaryDirectory() as directory:
                return self.run_cli(*args, output_dir=directory)
        env = dict(os.environ, MAKEFUN_OUTPUT_DIR=str(output_dir))
        return subprocess.run([sys.executable, str(ROOT / "main.py"), *args],
                              cwd=output_dir, env=env, capture_output=True, check=False)

    def test_cli_writes_formula_bytes_to_empty_output_directory(self):
        with tempfile.TemporaryDirectory() as output_dir:
            self.assertEqual(list(Path(output_dir).iterdir()), [])
            run = self.run_cli(output_dir=output_dir)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertEqual((Path(output_dir) / "entry.txt").read_bytes(),
                             (ROOT / "FORMULA.md").read_bytes())

    def test_entry_bytes_identical_across_two_empty_output_directories(self):
        with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
            for output_dir in (first, second):
                self.assertEqual(list(Path(output_dir).iterdir()), [])
                run = self.run_cli(output_dir=output_dir)
                self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertEqual((Path(first) / "entry.txt").read_bytes(),
                             (Path(second) / "entry.txt").read_bytes())

    def test_missing_formula_fails_without_creating_placeholder(self):
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory) / "main.py"
            script.write_bytes((ROOT / "main.py").read_bytes())
            output_dir = Path(directory) / "output"
            env = dict(os.environ, MAKEFUN_OUTPUT_DIR=str(output_dir))
            run = subprocess.run([sys.executable, str(script)], cwd=ROOT,
                                 env=env, capture_output=True, check=False)
            self.assertNotEqual(run.returncode, 0)
            self.assertIn(b"cannot read FORMULA.md", run.stderr)
            self.assertEqual(run.stdout, b"")
            self.assertFalse((output_dir / "entry.txt").exists())

    def test_parameter_ledger_matches_document(self):
        self.assertTrue(formula.ledger_matches())

    def test_eight_checks_match_document_headings(self):
        document = (ROOT / "FORMULA.md").read_text(encoding="utf-8")
        for i, name in enumerate(formula.CHECKS, 1):
            self.assertIn(f"### {i}. {name}", document)
        self.assertEqual([c["check"] for c in formula.evaluate(self.data)["checks"]], list(formula.CHECKS))

    def test_fixture_fires_each_family_and_filters_noise(self):
        result = formula.evaluate(self.data)
        self.assertEqual({a["family"] for a in result["alerts"]},
                         {"market", "activity", "whale", "social", "derivatives"})
        self.assertEqual(result["regime"], "normal")
        self.assertEqual(self.event("market", symbol="JUP")["status"], "filtered_noise")
        self.assertEqual(self.event("social", symbol="JUP")["status"], "filtered_noise")
        self.assertTrue(any(e["status"] == "suppressed_cooldown" for e in result["events"]))

    def test_move_and_volume_at_threshold_and_just_below(self):
        token = self.data["tokens"][1]
        token.update(price_start=100, price_end=104, reference_price=104, volume_ratio=1.5)
        self.assertEqual(self.event("market", symbol="JUP")["status"], "raised")
        token["volume_ratio"] = 1.499
        self.assertEqual(self.event("market", symbol="JUP")["status"], "filtered_noise")
        token.update(price_end=103.999, reference_price=103.999, volume_ratio=1.5)
        self.assertEqual(self.event("market", symbol="JUP")["status"], "below_trigger")

    def test_tradability_boundaries(self):
        token = self.data["tokens"][1]
        token.update(liquidity_usd=50000, age_hours=72, volume_usd=100000, buyers=50, top10_pct=60)
        self.assertEqual(formula.gate_reasons(token), [])
        for key, value in (("liquidity_usd", 49999), ("age_hours", 71.99),
                           ("volume_usd", 99999), ("buyers", 49), ("top10_pct", 60.01),
                           ("mint_authority", True), ("freeze_authority", True),
                           ("transferable", False), ("reference_price", 0.9)):
            with self.subTest(key=key):
                altered = copy.deepcopy(token)
                altered[key] = value
                self.assertTrue(formula.gate_reasons(altered))

    def test_activity_exact_thresholds_and_noise_gates(self):
        chain = self.sol["chain"]
        chain.update(tx_ratio=1.8, new_wallet_ratio=1.5, signer_ratio=1.3, persistence_windows=3, bot_pct=50)
        self.assertEqual(self.event("activity")["status"], "raised")
        chain["bot_pct"] = 50.01
        self.assertEqual(self.event("activity")["status"], "filtered_noise")
        chain.update(bot_pct=10, persistence_windows=2)
        self.assertEqual(self.event("activity")["status"], "filtered_noise")
        chain.update(persistence_windows=3, new_wallet_ratio=1.499)
        self.assertEqual(self.event("activity")["status"], "below_trigger")

    def test_whale_exact_threshold_and_internal_unknown_finality_filters(self):
        transfer = self.data["whale_transfers"][0]
        transfer.update(usd=250000, exchange_netflow_usd=200000)
        self.assertEqual(self.event("whale")["status"], "raised")
        for key, value in (("internal", True), ("finalized", False), ("exchange_known", False)):
            with self.subTest(key=key):
                altered = copy.deepcopy(self.data)
                altered["whale_transfers"][0][key] = value
                self.assertEqual(self.event("whale", altered)["status"], "filtered_noise")
        transfer["usd"] = 249999
        self.assertEqual(self.event("whale")["status"], "below_trigger")

    def test_social_boundary_and_independent_corroboration(self):
        social = self.sol["social"]
        social.update(z=2, mentions=100, authors=40, bot_pct=40, sources=2)
        self.assertEqual(self.event("social")["status"], "raised")
        social["z"] = 1.999
        self.assertEqual(self.event("social")["status"], "below_trigger")
        social.update(z=2, sources=1)
        self.assertEqual(self.event("social")["status"], "filtered_noise")
        social.update(sources=2, bot_pct=40.01)
        self.assertEqual(self.event("social")["status"], "filtered_noise")
        self.assertEqual(self.event("social", symbol="JUP")["status"], "filtered_noise")

    def test_derivatives_threshold_and_basis_venue_filters(self):
        deriv = self.sol["derivatives"]
        deriv.update(funding_pct=-0.03, oi_usd=20000000, oi_change_pct=10, basis_pct=0.5, venues=2)
        self.assertEqual(self.event("derivatives")["status"], "raised")
        self.assertEqual(self.event("derivatives")["direction"], "crowded_shorts")
        deriv["funding_pct"] = 0.02999
        self.assertEqual(self.event("derivatives")["status"], "below_trigger")
        deriv.update(funding_pct=0.03, basis_pct=0.501)
        self.assertEqual(self.event("derivatives")["status"], "filtered_noise")
        deriv.update(basis_pct=0.1, venues=1)
        self.assertEqual(self.event("derivatives")["status"], "filtered_noise")

    def test_quiet_sunday_tightens_triggers_without_forced_alerts(self):
        self.data.update(date="2026-12-06", as_of="2026-12-06T06:55:00+00:00",
                         sol_prices=[150] * 25, sol_volume_ratio=0.5)
        self.sol.update(price_end=150, reference_price=150, volume_ratio=0.5)
        # A genuinely quiet fixture must also remove the original large flows/crowded funding.
        for transfer in self.data["whale_transfers"]:
            transfer["usd"] = 100000
        self.sol["derivatives"].update(funding_pct=0.01, oi_change_pct=2)
        result = formula.evaluate(self.data)
        self.assertEqual(result["regime"], "quiet")
        self.assertEqual(result["alerts"], [])
        self.assertEqual(self.event("activity")["status"], "below_trigger")
        self.assertEqual(self.event("social")["status"], "below_trigger")

    def test_quiet_cap_and_higher_score_floor(self):
        self.data.update(sol_prices=[150] * 25, sol_volume_ratio=0.5)
        self.sol.update(price_end=150, reference_price=150, volume_ratio=0.5)
        other = self.data["tokens"][1]
        other.update(price_start=100, price_end=107, reference_price=107, volume_ratio=2)
        other["chain"].update(tx_ratio=3, new_wallet_ratio=2.5, signer_ratio=2, persistence_windows=3)
        other["social"].update(z=4, mentions=200, authors=100)
        other["derivatives"].update(funding_pct=0.06, oi_usd=50000000, oi_change_pct=20)
        result = formula.evaluate(self.data)
        self.assertEqual(len(result["alerts"]), 3)
        self.assertTrue(all(a["score"] >= 80 for a in result["alerts"]))
        self.assertTrue(any(e["status"] == "suppressed_cap" for e in result["events"]))

    def test_violent_circuit_breaker_requires_two_of_three(self):
        self.data["stablecoin_depeg_pct"] = 1
        self.data["tokens"][1].update(volume_ratio=1.5)
        result = formula.evaluate(self.data)
        self.assertEqual(result["regime"], "violent")
        self.assertEqual(len(result["alerts"]), 5)
        self.assertTrue(all(sum(a["confirmations"].values()) >= 2 for a in result["alerts"]))
        self.sol["chain"]["tx_ratio"] = 1
        self.data["tokens"][1].update(price_end=0.95, reference_price=0.95)
        self.data["tokens"][3].update(price_end=1.9, reference_price=1.9)
        event = self.event("market")
        self.assertEqual(sum(event["confirmations"].values()), 1)
        self.assertEqual(event["status"], "filtered_noise")

    def test_violent_regime_from_price_and_realized_volatility(self):
        data = copy.deepcopy(self.data)
        data["sol_prices"][-1] = 162
        self.assertEqual(formula.regime_for(data)[0], "violent")
        data["sol_prices"] = [150 if i % 2 == 0 else 160 for i in range(25)]
        self.assertEqual(formula.regime_for(data)[0], "violent")

    def test_repeat_alert_deduplicated_and_cooldown_boundary(self):
        ledger = formula.AlertLedger()
        candidate = self.candidate()
        self.assertEqual(ledger.reserve(candidate, 100000), "raised")
        self.assertEqual(ledger.reserve(candidate, 100001), "suppressed_cooldown")
        self.assertEqual(ledger.reserve(candidate, 121599), "suppressed_cooldown")
        self.assertEqual(ledger.reserve(candidate, 121600), "raised")

    def test_strength_and_score_escalations_have_minimum_wait(self):
        ledger = formula.AlertLedger()
        self.assertEqual(ledger.reserve(self.candidate(), 100000), "raised")
        self.assertEqual(ledger.reserve(self.candidate(strength=6), 101799), "suppressed_cooldown")
        self.assertEqual(ledger.reserve(self.candidate(strength=6), 101800), "escalated")
        self.assertEqual(ledger.reserve(self.candidate(strength=6, score=100), 103600), "escalated")
        self.assertEqual(ledger.reserve(self.candidate(strength=100, score=100), 100000), "suppressed_out_of_order")

    def test_daily_cap_and_dedup_persist_between_evaluations(self):
        ledger = formula.AlertLedger()
        first = formula.evaluate(self.data, ledger)
        second = formula.evaluate(self.data, ledger)
        self.assertEqual(len(first["alerts"]), 5)
        self.assertEqual(second["alerts"], [])
        self.assertEqual(ledger.sent_by_day["2026-12-07"], 5)
        self.assertEqual(len(ledger.seen), 5)

    def test_invalid_or_stale_data_fails_closed(self):
        for modifier in ("stale", "missing", "nan", "duplicate", "future", "history", "zero", "badbool"):
            with self.subTest(modifier=modifier):
                data = copy.deepcopy(self.data)
                if modifier == "stale":
                    data["source_age_s"]["helius"] = 301
                elif modifier == "missing":
                    del data["source_age_s"]["helius"]
                elif modifier == "nan":
                    data["tokens"][0]["social"]["z"] = float("nan")
                elif modifier == "duplicate":
                    data["whale_transfers"].append(copy.deepcopy(data["whale_transfers"][0]))
                elif modifier == "future":
                    data["source_age_s"]["helius"] = -1
                elif modifier == "history":
                    data["history_days"] = 29
                elif modifier == "zero":
                    data["sol_prices"][0] = 0
                else:
                    data["tokens"][0]["freeze_authority"] = "false"
                result = formula.evaluate(data)
                self.assertTrue(result["health"])
                self.assertEqual(result["alerts"], [])

    def test_empty_hourly_series_is_health_event_not_crash(self):
        self.data["sol_prices"] = []
        result = formula.evaluate(self.data)
        self.assertIn("need 25 hourly closes", result["health"])
        self.assertEqual(result["alerts"], [])
        self.assertEqual(result["regime"], "unavailable")
        self.assertIn("## Health", formula.render(self.data))

    def test_weekly_grade_uses_first_passage_and_excludes_pending(self):
        grade = formula.grade_week(self.data["weekly_outcomes"])
        self.assertEqual((grade["settled"], grade["hits"], grade["failures"], grade["pending"]), (20, 12, 8, 1))
        self.assertEqual(grade["hit_rate"], 0.6)
        self.assertEqual(grade["false_positive_rate"], 0.4)
        self.assertIn("shadow-only", grade["rule_change"])
        self.assertIn("2.0 -> 2.5", grade["rule_change"])
        self.assertIn("insufficient", formula.grade_week([])["rule_change"])
        self.assertEqual(formula.PARAMS["social_z"], 2)

    def test_two_subprocess_runs_byte_identical_and_action_log_valid(self):
        first, second = self.run_cli(), self.run_cli()
        self.assertEqual((first.returncode, second.returncode), (0, 0))
        self.assertEqual(first.stdout, second.stdout)
        self.assertEqual(first.stderr, b"")
        log = json.loads(first.stdout.decode().split("## JSON action log\n\n", 1)[1])
        self.assertEqual(len(log["alerts"]), 5)
        self.assertTrue(all(a["delivery"] == "offline_intent" for a in log["alerts"]))

    def test_cli_check_passes_and_list_is_ordered(self):
        checked = self.run_cli("--check")
        self.assertEqual(checked.returncode, 0, checked.stdout + checked.stderr)
        self.assertNotIn(b"FAIL", checked.stdout)
        self.assertIn(b"PASS entry.txt is written and byte-identical to FORMULA.md", checked.stdout)
        listed = self.run_cli("--list")
        self.assertEqual(listed.returncode, 0)
        self.assertEqual(listed.stdout.decode().splitlines(), list(formula.CHECKS))

    def test_cli_date_is_a_label_only_and_invalid_date_rejected(self):
        run = self.run_cli("--date", "2030-01-02")
        self.assertEqual(run.returncode, 0)
        self.assertTrue(run.stdout.startswith("# Daily Solana research — 2030-01-02".encode()))
        self.assertEqual(run.stdout.split(b"## JSON action log\n\n")[1],
                         self.run_cli().stdout.split(b"## JSON action log\n\n")[1])
        for invalid in ("2026-02-30", "20261207", "not-a-date"):
            self.assertNotEqual(self.run_cli("--date", invalid).returncode, 0)


if __name__ == "__main__":
    unittest.main()
