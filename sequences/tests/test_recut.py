"""Cutting stored observations again. That the cuts are those of the whole read is tested in search/tests/test_cut.py."""
import sys
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).parent.parent))
import recut  # noqa: E402

PROGRAM = f"""#!{sys.executable}
import sys
for line in sys.stdin:            # the region starts behind GGGG
    key, region, side, s = line.rstrip("\\n").split("\\t")
    if side == "left" and "GGGG" in s:
        print(key, s.index("GGGG") + 4, len(s), sep="\\t")
"""


def test_open_pieces_are_closed_and_everything_else_stays(tmp_path):
    program = tmp_path / "recut"
    program.write_text(PROGRAM)
    program.chmod(0o755)
    rows = [("r1", "ITS2", "AAGGGGCCT", "open", "closed", 5, 1), ("r2", "ITS2", "AAGGGGCCT", "open", "closed", 2, 0),
            ("r1", "ITS2", "AAGGGGCCT", "closed", "closed", 3, 0),      # the same bases, but whole already
            ("r1", "ITS2", "CCT", "closed", "closed", 7, 0), ("r1", "ITS2", "TTTT", "open", "closed", 1, 0), ("r1", "ITS", "AAGGGGCCT", "open", "closed", 1, 0),
            ("r1", "ITS1", "AAGGGGCCT", "closed", "open", 1, 0)]
    duckdb.execute(f"""copy (select run, region, sequence, l left_edge, r right_edge, c copies, m copies_mate, 0.5::float ee_mean, 0.5::float ee_min
        from (values {', '.join(map(str, rows))}) t(run, region, sequence, l, r, c, m)) to '{tmp_path}/in.parquet' (format parquet)""")
    assert recut.recut(tmp_path / "in.parquet", tmp_path / "out.parquet", "flanks", program) == (3, 1, 6)
    out = duckdb.execute(f"select * exclude (ee_mean, ee_min), ee_min is null from '{tmp_path}/out.parquet'").fetchall()
    assert sorted(out) == sorted([(r, g, "CCT" if s[0:4] == "AAGG" and (g, a, b) == ("ITS2", "open", "closed") else s, "closed" if (g, a, b) == ("ITS2", "open", "closed") and s != "TTTT" else a, b, c, m,
                                   (g, a, b) == ("ITS2", "open", "closed") and s != "TTTT") for r, g, s, a, b, c, m in rows])
