"""The labels on the search page's distance chart. Needs node, which runs the page's own function."""
import json
import pathlib
import subprocess

CHART = pathlib.Path(__file__).parents[2] / "web/assets/distances.js"
LABEL = 44  # pixels: "99.0%" at its size, with the space to its line


def test_no_percentage_covers_another_or_leaves_the_chart():
    cases = [(steps, last) for last in range(1, 70) for i in range(last + 1) for steps in [[i]] + [[i, j] for j in range(i + 1, last + 1)]]
    program = CHART.read_text() + ";console.log(JSON.stringify(JSON.parse(require('fs').readFileSync(0)).map(x => linesOf(...x))))"
    answers = json.loads(subprocess.run(["node", "-e", program], input=json.dumps(cases), capture_output=True, text=True, check=True).stdout)
    for (steps, last), lines in zip(cases, answers, strict=True):
        assert len(lines) == len(steps), "every line has a label"
        assert len({line["high"] for line in lines}) == len(lines), f"two labels on one row: {steps} of {last}"
        for width in (340, 1340):  # a phone and a desktop
            bar = min(59, width / (last + 1))
            for i, line in zip(steps, lines, strict=True):
                x = (i + 1) * bar
                assert (x - LABEL >= 0) if line["left"] else (x + LABEL <= (last + 1) * bar), f"{i} of {last} at {width}: outside the chart"
