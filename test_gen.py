import json
import subprocess
import os
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path


class GalleryTest(unittest.TestCase):
    def test_energy_resume(self):
        import gen as g
        with tempfile.TemporaryDirectory() as output, patch.object(g,"OUT",output), patch.dict(g.st):
            g.st.update(last_wh=1000.0, wh=0.0, energy_since="2026-12-16T13:50:02+01:00")
            for total in (1038.764,None,1363.705,1363.705):
                g.meter(total)
            g.write_status(None)
            status=json.loads((Path(output)/"status.json").read_text())
            self.assertEqual(status["wh"],363.705)
            self.assertEqual(status["czk"],2.18223)
            self.assertEqual(status["energy_since"],g.st["energy_since"])
            self.assertEqual(status["tariff_czk_kwh"],6)

    def test_recorded_time(self):
        import gen as g
        with tempfile.TemporaryDirectory() as output, patch.object(g,"OUT",output), patch.dict(g.st):
            g.st.update(runtime=12780, history_seconds=52953, timed_from=822)
            for _ in range(2):
                g.write_status(None)
                status=json.loads((Path(output)/"status.json").read_text())
                self.assertEqual(status["recorded_min"],1095)
                self.assertEqual(status["timed_from"],822)
                self.assertEqual(status["run_min"],213)
        with patch.dict(os.environ, GALERIE_REQUIRE_SYNC="1"), patch("os.path.exists",return_value=False):
            self.assertIsNone(g.tile_timestamp())

    def test_demo_resume(self):
        with tempfile.TemporaryDirectory() as output:
            for count in (1, 2):
                subprocess.run([sys.executable, str(Path(__file__).with_name("gen.py")),
                                "--demo", "1"], check=True,
                               env=dict(os.environ, GALERIE_OUT=output))
                root = Path(output)
                status = json.loads((root / "status.json").read_text())
                records = json.loads((root / "tiles.json").read_text())["items"]
                self.assertTrue(status["simulated"])
                self.assertEqual(status["icons"], count)
                self.assertEqual(len(records), count)
                self.assertEqual(records[-1]["x"], (count - 1) * 42)
                self.assertEqual(records[-1]["layer"], 1)

    def test_layers(self):
        with tempfile.TemporaryDirectory() as output, patch.dict(os.environ, GALERIE_OUT=output):
            import gen as g
            import importlib
            importlib.reload(g)
            self.assertEqual(g.OUT, output)
            Path(g.GAL).mkdir()
            g.fb[0] = 123
            g.st["idx"] = g.PTOTAL
            g.st["icons"] = 20
            g.tiles["1"] = {"layer": 1}
            g.snapshot()
            g.finish_layer()
            self.assertEqual(len(list(Path(g.GAL).glob("*.png"))), 2)
            g.fb[0] = 0
            g.st["layer"] = 0
            g.load_state()
            self.assertEqual((g.fb[0], g.st["layer"], g.st["idx"]), (123, 2, 0))
            for total in (100, 120, None, 2, 5):
                g.meter(total)
            self.assertEqual(g.st["wh"], 23)
            with patch.object(sys, "argv", ["gen.py", "--no-model", "--sim"]), \
                    patch.object(g.time, "sleep", side_effect=InterruptedError) as sleep:
                with self.assertRaises(InterruptedError):
                    g.main()
                self.assertTrue(0 < sleep.call_args.args[0] < 60)
            self.assertEqual(g.st["icons"], 21)
            Path(g.FB_RAW).write_bytes(b"bad")
            with self.assertRaises(OSError):
                g.load_state()


if __name__ == "__main__":
    unittest.main()
