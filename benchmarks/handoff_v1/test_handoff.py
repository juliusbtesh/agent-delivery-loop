import json
import unittest
from dataclasses import FrozenInstanceError
from pathlib import Path
from unittest.mock import patch

from handoff import InvalidHandoff, MAX_BYTES, parse_handoff, project_legacy_301

ROOT = Path(__file__).parent
SAMPLE = (ROOT / "example.json").read_bytes()
BASE = json.loads(SAMPLE)
LEGACY = dict(role="audit", slug="garden-intro", status="completed")


def encode(**fields):
    return json.dumps(fields).encode()


def record(**changes):
    return encode(**(BASE | changes))


class Structured(unittest.TestCase):
    def test_example_has_claims_only(self):
        data = parse_handoff(SAMPLE)
        self.assertEqual(data.origin, "adl.handoff/1")
        self.assertEqual(data.candidate, "a" * 64)
        self.assertEqual(data.handoff_sha256, "b" * 64)
        self.assertEqual((data.dispatch_round, data.supplied.review_attempt), (1, 2))
        self.assertEqual(data.supplied.content_verdict, "accepted")
        self.assertEqual(data.supplied.local_closure, "no-commit")
        self.assertIsNone(data.supplied.integration)
        self.assertIsNone(data.independently_verified_acceptance)
        with self.assertRaises(FrozenInstanceError):
            data.supplied.integration = "merged"

    def test_implementation_without_outcomes(self):
        obj = dict(BASE, role="implement", launch_id="f" * 32)
        del obj["supplied"]
        data = parse_handoff(encode(**obj))
        self.assertEqual(data.launch_id, "f" * 32)
        self.assertIsNone(data.supplied.content_verdict)
        self.assertIsNone(data.supplied.review_attempt)
        self.assertIsNone(data.supplied.local_closure)
        self.assertIsNone(data.supplied.integration)
        with self.assertRaises(InvalidHandoff):
            parse_handoff(record(role="implement"))

    def test_no_inference_even_with_commit_ids(self):
        for claims in (dict(content_verdict="accepted"),
                       dict(local_closure="committed", audited_commit="c" * 40),
                       dict(integration="merged", integration_commit="d" * 64),
                       dict(content_verdict="accepted", local_closure="blocked")):
            with self.subTest(claims=claims):
                data = parse_handoff(record(supplied=claims))
                for k, v in vars(data.supplied).items():
                    self.assertEqual(v, claims.get(k))
                self.assertIsNone(data.independently_verified_acceptance)

    def test_commit_claims_need_exact_corresponding_identity(self):
        for fields in (dict(audited_commit="d" * 40),
                       dict(local_closure="committed"),
                       dict(local_closure="committed", audited_commit="a" * 41),
                       dict(local_closure="no-commit", audited_commit="a" * 64),
                       dict(integration="merged"),
                       dict(integration="not merged", integration_commit="a" * 40),
                       dict(integration="merged", integration_commit="abcdef0")):
            with self.subTest(fields=fields), self.assertRaises(InvalidHandoff):
                parse_handoff(record(supplied=fields))

    def test_refuse_extra_keys_and_self_attestation(self):
        for field in ("verified", "independently_verified_acceptance", "authority",
                      "run", "approved", "next_action", "extra"):
            for raw in (record(**{field: True}), record(supplied={field: True})):
                with self.subTest(field=field), self.assertRaises(InvalidHandoff):
                    parse_handoff(raw)

    def test_identity_and_schema_are_required(self):
        for key in ("slug", "role", "schema", "candidate", "handoff_sha256", "dispatch_round"):
            obj = BASE.copy()
            del obj[key]
            with self.subTest(key=key), self.assertRaises(InvalidHandoff):
                parse_handoff(encode(**obj))
        for changes in (dict(schema="adl.handoff/2"), dict(role="lead"), dict(slug="../notes"),
                        dict(slug="a"*97), dict(launch_id="a"*31), dict(candidate="A"*64),
                        dict(handoff_sha256="a"*64+"\n"), dict(candidate=[])):
            with self.subTest(changes=changes), self.assertRaises(InvalidHandoff):
                parse_handoff(record(**changes))

    def test_counters_are_distinct_bounded_integers(self):
        self.assertEqual(parse_handoff(record(supplied={"review_attempt": 0})).supplied.review_attempt, 0)
        self.assertEqual(parse_handoff(record(dispatch_round=999999999)).dispatch_round, 999999999)
        with self.assertRaises(InvalidHandoff):
            parse_handoff(record(dispatch_round=0))
        for value in (-1, True, False, 1.0, None, "1", 1000000000):
            for raw in (record(dispatch_round=value), record(supplied={"review_attempt": value})):
                with self.subTest(value=value), self.assertRaises(InvalidHandoff):
                    parse_handoff(raw)

    def test_unknown_is_omission_only(self):
        for obj in (None, [], {"integration": None}, {"content_verdict": "unknown"},
                    {"local_closure": "no_commit"}, {"integration": True}):
            with self.subTest(obj=obj), self.assertRaises(InvalidHandoff):
                parse_handoff(record(supplied=obj))

    def test_malformed_json_and_duplicate_fields(self):
        for raw in (None, "{}", b"", b"\xff", b"[]", b"null", SAMPLE + b"{}",
                    b"[" * 2000 + b"]" * 2000,
                    SAMPLE.replace(b'"role":', b'"role":"audit","role":'),
                    SAMPLE.replace(b'"review_attempt": 2', b'"review_attempt":2,"review_attempt":3'),
                    SAMPLE.replace(b'"review_attempt": 2', b'"review_attempt":NaN')):
            with self.assertRaises(InvalidHandoff):
                parse_handoff(raw)

    def test_byte_limit(self):
        raw = SAMPLE.ljust(MAX_BYTES)
        self.assertEqual(parse_handoff(raw), parse_handoff(SAMPLE))
        with self.assertRaises(InvalidHandoff):
            parse_handoff(raw + b" ")

    def test_schema_inventory_and_enums(self):
        schema = json.loads((ROOT / "handoff-v1.schema.json").read_bytes())
        self.assertEqual(set(schema["required"]), BASE.keys() - {"supplied"})
        claims = schema["properties"]["supplied"]
        self.assertEqual(set(claims["properties"]), set(vars(parse_handoff(SAMPLE).supplied)))
        for key, spec in claims["properties"].items():
            for value in spec.get("enum", []):
                obj = {key: value}
                if value == "committed":
                    obj["audited_commit"] = "e"*40
                if value == "merged":
                    obj["integration_commit"] = "f"*40
                self.assertEqual(getattr(parse_handoff(record(supplied=obj)).supplied, key), value)


class Legacy(unittest.TestCase):
    def test_implementation_candidate_has_no_review(self):
        d = project_legacy_301(encode(**dict(LEGACY, role="implement"), candidate="d"*64))
        self.assertEqual(d.candidate, "d"*64)
        self.assertIsNone(d.supplied.content_verdict)
        self.assertIsNone(d.supplied.review_attempt)
        self.assertIsNone(d.independently_verified_acceptance)

    def test_audit_outcomes_survive_projection(self):
        for verdict in ("cannot_verify", "remediation_needed"):
            d = project_legacy_301(encode(**LEGACY, verdict=verdict))
            self.assertEqual(d.supplied.content_verdict, verdict)
            self.assertIsNone(d.supplied.local_closure)
        d = project_legacy_301(encode(**LEGACY, verdict="accepted", closure="pending_visual",
                                      audited_commit=None))
        self.assertEqual(d.supplied.local_closure, "pending_visual")
        self.assertIsNone(d.supplied.audited_commit)

    def test_no_commit_projection(self):
        old = encode(**LEGACY, verdict="accepted", closure="no_commit", audited_commit=None)
        d = project_legacy_301(old)
        self.assertEqual(d.origin, "legacy-3.0.1")
        self.assertIsNone(d.dispatch_round)
        self.assertIsNone(d.handoff_sha256)
        self.assertEqual(d.supplied.local_closure, "no-commit")
        self.assertIsNone(d.supplied.integration)
        self.assertIsNone(d.independently_verified_acceptance)

    def test_accepted_and_blocked_are_compatible(self):
        d = project_legacy_301(encode(**dict(LEGACY, status="blocked"),
                                      verdict="accepted", closure="blocked"))
        self.assertEqual(d.legacy_status, "blocked")
        self.assertEqual(d.supplied.content_verdict, "accepted")
        self.assertEqual(d.supplied.local_closure, "blocked")
        self.assertIsNone(d.independently_verified_acceptance)

    def test_completed_and_passed_do_not_supply_a_verdict(self):
        with patch("builtins.open", side_effect=AssertionError), \
                patch.object(Path, "open", side_effect=AssertionError):
            d = project_legacy_301(encode(**LEGACY, result="passed", exit_code=0,
                                          handoff="invented.audit.md", verified=True,
                                          integration="merged", head="a"*40))
        self.assertTrue(all(v is None for v in vars(d.supplied).values()))
        self.assertIsNone(d.independently_verified_acceptance)

    def test_committed_is_only_a_claim(self):
        d = project_legacy_301(encode(**LEGACY, verdict="accepted", candidate="b"*64,
                                      closure="committed", audited_commit="c"*40))
        self.assertEqual(d.supplied.audited_commit, "c"*40)
        self.assertIsNone(d.supplied.integration)
        self.assertIsNone(d.independently_verified_acceptance)

    def test_no_implicit_conversion_or_downgrade(self):
        with self.assertRaises(InvalidHandoff):
            parse_handoff(encode(**LEGACY))
        for data in (SAMPLE, b"Verdict: Accepted", encode(**LEGACY, schema_version=2),
                     encode(**LEGACY, schema="adl.handoff/2"), encode(**LEGACY, supplied={}),
                     encode(**LEGACY, verdict="done"), encode(**LEGACY, closure="committed")):
            with self.assertRaises(InvalidHandoff):
                project_legacy_301(data)


if __name__ == "__main__":
    unittest.main()
