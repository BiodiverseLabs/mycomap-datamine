"""The search page's distance chart: its labels, and what its bars set merging to. Needs node, which runs the page's own function."""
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


def test_a_bar_sets_merging_to_a_percentage_that_takes_it_in():
    cases = [(0, 354, 100), (1, 354, 99.72), (3, 374, 99.2), (5, 354, 97.37), (7, 354, None), (40, 60, 33.3)]
    program = CHART.read_text() + ";console.log(JSON.stringify(JSON.parse(require('fs').readFileSync(0)).map(x => mergeFor(x[0], x[1], x[2] ?? undefined))))"
    answers = json.loads(subprocess.run(["node", "-e", program], input=json.dumps(cases), capture_output=True, text=True, check=True).stdout)
    assert answers[0] == 100, "no difference is 100%"
    assert answers[1] == 99.7, "rounded down, so that the bar is taken in"
    assert answers[2] == 99.1, "matches compared over more bases don't make it stricter"
    assert answers[3] == 97.3, "when all were compared over fewer bases, the closest of them decides"
    assert answers[4] == 98, "an empty bar counts over the whole length"
    assert answers[5] == 50, "never less than the box allows"


def test_bars_past_a_list_that_was_cut_short_cannot_be_merged():
    program = CHART.read_text() + ";console.log(JSON.stringify([reachOf([0, 0, 0], 5, 6), reachOf([0, 2, 1], 5, 6), reachOf([0, 2, 1], 3, 6), reachOf([], 4, 6)]))"
    answers = json.loads(subprocess.run(["node", "-e", program], capture_output=True, text=True, check=True).stdout)
    assert answers == [0, 2, 6, 0], "up to the farthest match listed, or as far as the search looks when all are listed"
