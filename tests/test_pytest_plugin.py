"""Tests for the plugin's bookkeeping of test results.

The plugin files every test's score under a key, then looks that key up twice:
once to attach the tier, and once to build the report. A key that is written
one way and read another is not a wrong number in a report, it is a KeyError
during collection that takes the whole session down before a single test runs.
So these check the shapes a test can take: inside a class, parametrized, and
tiered alongside untiered ones.

Each session runs in a subprocess, for two reasons. The plugin keeps its
registry in module-level state that the session we are already inside has
filled. And a session that dies takes its own report with it, so a regression
here has to be observed from outside to be reported as a failure.
"""
import json
import os
import subprocess
import sys

# Imported as the module, since pytest tries to collect anything named Test*.
from byu_pytest_utils.html_comparison import models
from byu_pytest_utils.html_comparison.renderers import TieredTestRenderer


def run_pytest(tmp_path, source: str, gradescope: bool = False, options=()):
    """Run one pytest session over `source` in a directory of its own."""
    (tmp_path / "test_generated.py").write_text(source)

    env = dict(os.environ)
    if gradescope:
        env["GRADESCOPE"] = "1"
    else:
        env.pop("GRADESCOPE", None)

    return subprocess.run(
        [sys.executable, "-m", "pytest", "test_generated.py", "-q", "-p", "no:randomly", *options],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        env=env,
    )


def scores(tmp_path, source: str) -> dict:
    """The score each test earned, as the autograder would record it."""
    result = run_pytest(tmp_path, source, gradescope=True)
    assert_session_survived(result)

    graded = json.loads((tmp_path / "results.json").read_text())
    return {t["name"]: (t["score"], t["max_score"]) for t in graded["tests"]}


def assert_session_survived(result):
    output = result.stdout + result.stderr
    assert "INTERNALERROR" not in output, output
    assert result.returncode == 0, output


def test_dialog_collection_and_selected_runtime_scores(tmp_path):
    """Both the in-process and external dialog must wait for their own test item."""
    source = """
import sys
from byu_pytest_utils import dialog, dialog_exec, max_score, ensure_missing

@max_score(10)
@dialog('expected.txt', 'student.py')
def test_script():
    pass

@max_score(10)
@ensure_missing('observed.txt')
@dialog_exec('expected.txt', sys.executable, 'student.py', 'file', output_file='observed.txt')
def test_external():
    pass
"""
    (tmp_path / "expected.txt").write_text("Correct: ``yes;answer;50`` ``yes;second;50``\n")
    (tmp_path / "student.py").write_text(
        "import sys\n"
        "from pathlib import Path\n"
        "with Path('runs.txt').open('a') as log:\n"
        "    log.write('run\\n')\n"
        "if len(sys.argv) > 1:\n"
        "    Path('observed.txt').write_text('Correct: yes xxx\\n')\n"
        "else:\n"
        "    print('Correct: yes yes')\n"
    )
    observed = tmp_path / "observed.txt"
    observed.write_text("keep during collection")
    runs = tmp_path / "runs.txt"
    collection = run_pytest(tmp_path, source, options=("--collect-only",))
    assert_session_survived(collection)
    for name in ("test_script[stdout]", "test_external[expected.txt]"):
        assert f"test_generated.py::{name}" in collection.stdout
    assert not runs.exists()
    assert observed.read_text() == "keep during collection"

    single = run_pytest(tmp_path, source, gradescope=True, options=("-k", "test_script"))
    assert_session_survived(single)
    assert runs.read_text().splitlines() == ["run"]
    assert observed.read_text() == "keep during collection"

    whole = run_pytest(tmp_path, source, gradescope=True)
    assert whole.returncode == 1, whole.stdout + whole.stderr
    assert "1 failed, 1 passed" in whole.stdout
    assert runs.read_text().splitlines() == ["run"] * 3
    results = json.loads((tmp_path / "results.json").read_text())
    earned = {test["name"]: (test["score"], test["max_score"]) for test in results["tests"]}
    assert earned == {"test_script": (10, 10), "test_external": (5, 10)}


def test_missing_dialog_key_fails_the_item_at_runtime(tmp_path):
    source = """
from byu_pytest_utils import dialog, max_score

@max_score(4)
@dialog('missing-key.txt', 'student.py')
def test_missing_key():
    pass
"""
    collection = run_pytest(tmp_path, source, options=("--collect-only",))
    assert_session_survived(collection)
    assert "test_generated.py::test_missing_key[stdout]" in collection.stdout

    runtime = run_pytest(tmp_path, source, gradescope=True)
    assert runtime.returncode == 1, runtime.stdout + runtime.stderr
    assert "FAILED test_generated.py::test_missing_key[stdout]" in runtime.stdout
    assert "missing-key.txt" in runtime.stdout
    result, = json.loads((tmp_path / "results.json").read_text())["tests"]
    assert (result["score"], result["max_score"]) == (0, 4)


def test_a_test_inside_a_class_runs(tmp_path):
    assert_session_survived(run_pytest(
        tmp_path,
        "class TestGrouped:\n"
        "    def test_in_a_class(self):\n"
        "        assert True\n",
    ))


def test_a_parametrized_test_runs(tmp_path):
    assert_session_survived(run_pytest(
        tmp_path,
        "import pytest\n"
        "\n"
        "@pytest.mark.parametrize('n', [1, 2])\n"
        "def test_parametrized(n):\n"
        "    assert n\n",
    ))


def test_a_parametrized_test_inside_a_class_runs(tmp_path):
    assert_session_survived(run_pytest(
        tmp_path,
        "import pytest\n"
        "\n"
        "class TestGrouped:\n"
        "    @pytest.mark.parametrize('n', [1, 2])\n"
        "    def test_parametrized(self, n):\n"
        "        assert n\n",
    ))


def test_a_tiered_run_still_works(tmp_path):
    """The ordinary case, so the fix for the others cannot quietly break it."""
    assert_session_survived(run_pytest(
        tmp_path,
        "from byu_pytest_utils import max_score, tier\n"
        "\n"
        "@tier('basic', 1)\n"
        "@max_score(10)\n"
        "def test_first():\n"
        "    assert True\n",
    ))


def test_a_tiered_and_an_untiered_test_in_one_run(tmp_path):
    """Running a directory mixes files, and an untiered test has no priority
    to sort by. Sorting it against a tiered one raised a TypeError."""
    result = run_pytest(
        tmp_path,
        "from byu_pytest_utils import max_score, tier\n"
        "\n"
        "@tier('basic', 1)\n"
        "@max_score(10)\n"
        "def test_tiered():\n"
        "    assert True\n"
        "\n"
        "def test_untiered():\n"
        "    assert True\n",
    )

    assert "TypeError" not in result.stdout + result.stderr
    assert_session_survived(result)


def test_a_test_inside_a_class_is_worth_its_declared_score(tmp_path):
    """The quiet half. A test filed under a key nobody looks up is graded out
    of nothing, which is a passing student with a zero rather than a crash."""
    earned = scores(
        tmp_path,
        "from byu_pytest_utils import max_score\n"
        "\n"
        "class TestGrouped:\n"
        "    @max_score(10)\n"
        "    def test_in_a_class(self):\n"
        "        assert True\n",
    )

    assert earned == {"TestGrouped::test_in_a_class": (10, 10)}


def test_a_parametrized_test_is_worth_its_declared_score(tmp_path):
    earned = scores(
        tmp_path,
        "import pytest\n"
        "\n"
        "from byu_pytest_utils import max_score\n"
        "\n"
        "@pytest.mark.parametrize('n', [1, 2])\n"
        "@max_score(10)\n"
        "def test_parametrized(n):\n"
        "    assert n\n",
    )

    assert earned == {"test_parametrized": (10, 10)}


def test_a_tiered_run_is_graded_as_tiered_whichever_test_comes_first(tmp_path):
    """The grading side used to ask only the first result whether the run was
    tiered, while the HTML report asked all of them. Disagreeing cost a test
    its line in the autograder output."""
    earned = scores(
        tmp_path,
        "from byu_pytest_utils import max_score, tier\n"
        "\n"
        "def test_untiered_and_first():\n"
        "    assert True\n"
        "\n"
        "@tier('basic', 1)\n"
        "@max_score(10)\n"
        "def test_tiered():\n"
        "    assert True\n",
    )

    assert "basic" in earned


def _result(name, tier=None, priority=None, passed=True):
    return models.TestResults(
        test_name=name,
        test_tier=tier,
        test_priority=priority,
        score=1 if passed else 0,
        max_score=1,
        observed="",
        expected="",
        passed=passed,
    )


def test_tiers_are_ordered_by_priority():
    order = TieredTestRenderer.get_tier_order(
        [_result("c", "advanced", 3), _result("a", "basic", 1), _result("b", "core", 2)]
    )
    assert order == ["basic", "core", "advanced"]


def test_an_untiered_test_sorts_last():
    """Not merely somewhere: a failure in the first tier marks every tier
    behind it as skipped, so an untiered test at the front would hide them."""
    order = TieredTestRenderer.get_tier_order(
        [_result("loose"), _result("a", "basic", 1), _result("b", "core", 2)]
    )
    assert order == ["basic", "core", None]
