from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

from radar.config import ConfigError, enabled_companies, load_config, parse_yaml_subset

SAMPLE = """# leading comment
work_authorization:
  - United States

locations:
  remote_scope:
    - US
    - United States
  home_metro:
    - Los Angeles      # trailing comment
  relocation_metros:
    - Chicago
  international:
    - Canada

role_families:
  - name: ai_deployment
    resume_baseline: A
    titles:
      - forward deployed
    guarded_titles:
      - solutions architect
    requires_context:
      - ai
  - name: product
    resume_baseline: B
    titles:
      - product manager

exclude_titles:
  - intern

scoring:
  models:
    - model/one:free
  context_files:
    - Resumes/README.md
  limit: 25
  time_budget: 600

companies:
  - {name: Acme, ats: greenhouse, slug: acme, enabled: true}
  - {name: Globex, ats: ashby, slug: globex, enabled: false}
"""


class ParserTests(unittest.TestCase):
    def test_parses_nested_mappings_and_lists(self):
        data = parse_yaml_subset(SAMPLE)
        self.assertEqual(data["work_authorization"], ["United States"])
        self.assertEqual(data["locations"]["remote_scope"], ["US", "United States"])
        self.assertEqual(data["locations"]["home_metro"], ["Los Angeles"])

    def test_strips_trailing_comments_but_not_hashes_in_words(self):
        data = parse_yaml_subset("skills:\n  - C# development\n  - Python  # a note\n")
        self.assertEqual(data["skills"], ["C# development", "Python"])

    def test_parses_list_items_that_open_mappings(self):
        families = parse_yaml_subset(SAMPLE)["role_families"]
        self.assertEqual(len(families), 2)
        self.assertEqual(families[0]["name"], "ai_deployment")
        self.assertEqual(families[0]["titles"], ["forward deployed"])
        self.assertEqual(families[1]["resume_baseline"], "B")
        # The second family has no guarded titles; it must not inherit the first's.
        self.assertNotIn("guarded_titles", families[1])

    def test_parses_inline_objects(self):
        companies = parse_yaml_subset(SAMPLE)["companies"]
        self.assertEqual(companies[0]["name"], "Acme")
        self.assertEqual(companies[1]["enabled"], "false")

    def test_empty_input_is_safe(self):
        self.assertEqual(parse_yaml_subset(""), {})

    def test_a_bare_word_where_a_key_belongs_is_an_error(self):
        with self.assertRaises(ConfigError):
            parse_yaml_subset("this is not a key\n")


class LoadConfigTests(unittest.TestCase):
    def _repo(self, tmp, text=SAMPLE):
        root = Path(tmp)
        (root / "radar.config.yml").write_text(text, encoding="utf-8")
        return root

    def test_loads_every_section(self):
        with tempfile.TemporaryDirectory() as tmp:
            c = load_config(self._repo(tmp))
            self.assertEqual(c.work_authorization, ["United States"])
            self.assertEqual(c.home_metro, ["Los Angeles"])
            self.assertEqual([f.name for f in c.families], ["ai_deployment", "product"])
            self.assertEqual(c.limit, 25)
            self.assertEqual(c.time_budget, 600.0)
            self.assertEqual(c.models, ["model/one:free"])

    def test_baseline_lookup_by_family(self):
        with tempfile.TemporaryDirectory() as tmp:
            c = load_config(self._repo(tmp))
            self.assertEqual(c.baseline_for("ai_deployment"), "A")
            self.assertEqual(c.baseline_for("product"), "B")
            self.assertEqual(c.baseline_for("nope"), "")

    def test_disabled_companies_are_excluded(self):
        with tempfile.TemporaryDirectory() as tmp:
            names = [e["name"] for e in enabled_companies(load_config(self._repo(tmp)))]
            self.assertEqual(names, ["Acme"])

    def test_missing_config_names_the_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ConfigError) as ctx:
                load_config(Path(tmp))
            self.assertIn("radar.config.yml", str(ctx.exception))

    def test_no_role_families_is_rejected(self):
        text = SAMPLE.replace("role_families:", "unused_families:")
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ConfigError) as ctx:
                load_config(self._repo(tmp, text))
            self.assertIn("role_families", str(ctx.exception))

    def test_no_companies_is_rejected(self):
        text = SAMPLE[: SAMPLE.index("companies:")]
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ConfigError) as ctx:
                load_config(self._repo(tmp, text))
            self.assertIn("companies", str(ctx.exception))

    def test_a_company_missing_a_slug_is_rejected(self):
        text = SAMPLE.replace("{name: Acme, ats: greenhouse, slug: acme, enabled: true}",
                              "{name: Acme, ats: greenhouse, enabled: true}")
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ConfigError):
                enabled_companies(load_config(self._repo(tmp, text)))

    def test_the_shipped_config_parses(self):
        c = load_config(ROOT)
        self.assertTrue(c.families)
        self.assertTrue(enabled_companies(c))
        for entry in enabled_companies(c):
            self.assertIn(entry["ats"], {"greenhouse", "ashby", "lever", "workday"})


if __name__ == "__main__":
    unittest.main()
