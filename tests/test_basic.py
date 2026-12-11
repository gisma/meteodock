import unittest
from datetime import datetime, timezone
from pathlib import Path

from meteodock.config import Area, Config, Param
from meteodock.feed import field_url, parse_run, step_token
from meteodock.schedule import runs_in_window


def cfg(**kw):
    base = dict(base_url="https://example/icon-d2", attribution="", licence="", user_agent="t",
                timeout_s=5, root=Path("/tmp/x"), window_hours=27, lead_hours=(1, 2, 3),
                area=Area(5.8, 11.7, 49.3, 54.0, 0.1, ""), params=())
    base.update(kw)
    return Config(**base)


class T(unittest.TestCase):
    def test_catalogue(self):
        try:
            from meteodock.vertices import find_in_catalogue
        except ImportError:
            self.skipTest("netCDF4 not installed")
        xml = ('<grid><url>http://x/grids/public/edzw/icon_grid_0047_R19B07_L.nc</url></grid>'
               '<grid><url>http://x/grids/public/edzw/icon_grid_0047_R19B07_L_lbc.nc</url></grid>'
               '<grid><url>http://x/grids/public/edzw/icon_grid_0026_R03B07_G.nc</url></grid>')
        self.assertEqual(find_in_catalogue(xml, 47), ["http://x/grids/public/edzw/icon_grid_0047_R19B07_L.nc"])

    def test_url(self):
        run = datetime(2026, 10, 18, 18, tzinfo=timezone.utc)
        self.assertEqual(field_url("B", "U_10M", run, 0),
                         "B/p/U_10M/r/2026-10-18T18%3A00/s/PT000H00M.grib2")
        self.assertEqual(field_url("B", "W_SO", run, 75, ("106", "1")),
                         "B/p/W_SO/lvt1/106/lv1/1/r/2026-10-18T18%3A00/s/PT001H15M.grib2")

    def test_steps(self):
        c = cfg()
        self.assertEqual(c.steps_for(Param("T_2M", "instant")), [60, 120, 180])
        q = c.steps_for(Param("TOT_PREC", "accum_since_start", 15))
        self.assertEqual((q[0], q[-1], len(q)), (15, 180, 12))

    def test_runs(self):
        now = datetime(2026, 12, 1, 10, 20, tzinfo=timezone.utc)
        runs = runs_in_window(27, now)
        self.assertEqual(runs[-1].hour, 9)
        self.assertTrue(all(r.hour % 3 == 0 for r in runs))
        self.assertEqual(len(runs), 9)

    def test_parse(self):
        self.assertEqual(parse_run("2026-10-18T18:00").hour, 18)
        self.assertEqual(step_token(195), "PT003H15M")


if __name__ == "__main__":
    unittest.main()
