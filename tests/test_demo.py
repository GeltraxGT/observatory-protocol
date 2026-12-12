"""Static checks for the Slice C demo (no browser, no network).

The demo must be self-contained: zero external resources, labelled as an
in-browser simulation, with the scheduler toggle, weather/seeing readout,
target queue, ToO interrupt, counters in words, a loading state, keyboard
controls and prefers-reduced-motion support.
"""

import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
INDEX = WEB / "index.html"
SCRIPT = WEB / "observatory.js"
ROOT_INDEX = ROOT / "index.html"

SCHEDULERS = ("classical", "fifo", "priority", "observatory")
SCENARIOS = ("clear", "variable", "stormy", "too_heavy")


def read(path):
    return path.read_text(encoding="utf-8")


class DemoFilesTest(unittest.TestCase):
    def test_files_exist(self):
        for path in (INDEX, SCRIPT, ROOT_INDEX):
            self.assertTrue(path.is_file(), f"missing {path.relative_to(ROOT)}")

    def test_root_index_redirects_to_web(self):
        html = read(ROOT_INDEX)
        self.assertIn('url=web/', html)
        self.assertIn('href="web/"', html)

    def test_index_loads_local_script_only(self):
        html = read(INDEX)
        self.assertIn('<script src="observatory.js"></script>', html)


class NoExternalResourcesTest(unittest.TestCase):
    def test_no_external_urls_anywhere(self):
        for path in (INDEX, SCRIPT, ROOT_INDEX):
            text = read(path)
            self.assertIsNone(
                re.search(r"https?://", text),
                f"external URL in {path.relative_to(ROOT)}",
            )
            self.assertIsNone(
                re.search(r"""(?:src|href)\s*=\s*["']//""", text),
                f"protocol-relative URL in {path.relative_to(ROOT)}",
            )
            self.assertNotIn("@import", text)
            self.assertIsNone(re.search(r"url\(\s*['\"]?https?:", text))

    def test_no_external_asset_tags(self):
        html = read(INDEX)
        for tag in ("<link", "<img", "<iframe", "<video", "<audio", "<source"):
            self.assertNotIn(tag, html, f"unexpected {tag} tag in demo page")


class LabelsAndControlsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = read(INDEX)
        cls.js = read(SCRIPT)

    def test_labelled_in_browser_simulation(self):
        self.assertIn("In-browser simulation", self.html)
        self.assertIn("simulation", self.html.lower())

    def test_scheduler_toggle_all_four(self):
        for name in SCHEDULERS:
            self.assertIn(f'data-scheduler="{name}"', self.html)
            self.assertIn(f'"{name}"', self.js)

    def test_scenarios_present(self):
        for name in SCENARIOS:
            self.assertIn(f'value="{name}"', self.html)
            self.assertIn(f'"{name}"', self.js)

    def test_weather_and_seeing_readout(self):
        for label in ("Seeing", "Cloud", "Dome", "arcsec"):
            self.assertIn(label, self.html)

    def test_counters_in_words(self):
        for label in (
            "Science yield",
            "Completed proposals",
            "Weather-lost blocks",
            "Observed blocks",
            "Excellent seeing wasted",
        ):
            self.assertIn(label, self.html)

    def test_target_queue_and_too_button(self):
        self.assertIn("Target queue", self.html)
        self.assertIn("Trigger ToO interrupt", self.html)
        self.assertIn("target of opportunity", self.html.lower())

    def test_canvas_dome_and_sky(self):
        self.assertIn("<canvas", self.html)
        self.assertIn('role="img"', self.html)
        self.assertIn("telescope dome", self.html.lower())
        self.assertIn("drawSky", self.js)

    def test_loading_state(self):
        self.assertIn('id="loading"', self.html)
        self.assertIn("Opening the dome", self.html)
        self.assertIn("loading.hidden", self.js)

    def test_keyboard_controls(self):
        self.assertIn("Keyboard:", self.html)
        self.assertIn("keydown", self.js)
        for key in ('" "', '"."', '"t"', '"r"'):
            self.assertIn(key, self.js)

    def test_prefers_reduced_motion(self):
        self.assertIn("prefers-reduced-motion", self.html)
        self.assertIn("prefers-reduced-motion", self.js)
        self.assertIn("reducedMotion", self.js)


class MiniatureRulesTest(unittest.TestCase):
    """The JS mirrors the contract rules in miniature (string-level checks)."""

    @classmethod
    def setUpClass(cls):
        cls.js = read(SCRIPT)

    def test_quality_formula_documented_and_implemented(self):
        self.assertIn("max(0.15, (max_seeing/seeing)^2)", self.js)
        self.assertIn("Math.max(0.15, r * r)", self.js)

    def test_classical_no_substitution(self):
        self.assertIn("no substitution", self.js)
        self.assertIn("roster", self.js)

    def test_observatory_condition_matching(self):
        self.assertIn("condition-matched", self.js)
        self.assertIn("excellent seeing", self.js.lower())
        # excellent-seeing waste threshold from the contract
        self.assertIn("cond.seeing <= 0.8", self.js)
        self.assertIn("maxSeeing >= 1.8", self.js)

    def test_too_preemption_and_resume(self):
        self.assertIn("preempts", self.js)
        self.assertIn("progress are kept", self.js)
        self.assertIn("injectToo", self.js)
        self.assertIn("expired unstarted", self.js)

    def test_weather_closures(self):
        self.assertIn("weatherLostBlocks", self.js)
        self.assertIn("Dome closed", self.js)

    def test_identical_inputs_across_schedulers(self):
        # independent RNG streams per generator, seeded deterministically
        self.assertIn("makeRng(seed * 7919", self.js)
        self.assertIn("makeRng(seed * 104729", self.js)
        self.assertIn("identical proposals and identical weather", read(INDEX))

    def test_accounting_counters(self):
        for key in (
            "observedBlocks",
            "weatherLostBlocks",
            "idleBlocks",
            "scienceYield",
            "tooMeanLatencyBlocks",
            "fairnessJain",
            "excellentSeeingWastedBlocks",
        ):
            self.assertIn(key, self.js)


if __name__ == "__main__":
    unittest.main()
