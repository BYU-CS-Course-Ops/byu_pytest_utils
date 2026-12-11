"""
A script run by `dialog` shares the pytest process. One that never finishes,
or that calls exit(), must fail (or end) its own test, not take the run down.
"""
import builtins
import subprocess
import sys
import time

from byu_pytest_utils import run_script
from byu_pytest_utils.dialog import MAX_REPORTED_OUTPUT, SCRIPT_TIMEOUT_ENV


def run(tmp_path, script, expected, **kwargs):
    (tmp_path / 'script.py').write_text(script)
    (tmp_path / 'expected.txt').write_text(expected)
    start = time.time()
    stats = run_script(tmp_path / 'script.py', expected_stdio=tmp_path / 'expected.txt', **kwargs)
    return stats['stdout'], time.time() - start


def test_infinite_loop_is_stopped(tmp_path):
    result, seconds = run(tmp_path, "print('bar')\nwhile True:\n    pass\nprint('foo')\n", 'bar\nfoo\n', timeout=1)
    observed = result['observed'].replace('~', '')
    assert not result['passed']
    assert seconds < 5
    assert observed.startswith('bar\n')
    assert 'did not finish within 1 seconds; do you have an infinite loop?' in observed
    # Where it was stopped: the loop, which is line 2 or 3 depending on the Python version
    assert 'script.py", line 2' in observed or 'script.py", line 3' in observed


def test_infinite_loop_that_catches_exceptions_is_stopped(tmp_path):
    script = (
        "while True:\n"
        "    try:\n"
        "        int('x')\n"
        "    except Exception:\n"
        "        pass\n"
    )
    result, seconds = run(tmp_path, script, 'done\n', timeout=1)
    assert not result['passed']
    assert seconds < 5
    assert 'do you have an infinite loop?' in result['observed'].replace('~', '')


def test_loop_asking_for_input_forever_is_stopped(tmp_path):
    script = (
        "while True:\n"
        "    try:\n"
        "        number = int(input('Number: '))\n"
        "    except:\n"
        "        print('Try again')\n"
    )
    result, seconds = run(tmp_path, script, 'Number: <<1>>\n', timeout=30)
    assert not result['passed']
    assert seconds < 20
    assert 'do you have an infinite loop?' in result['observed'].replace('~', '')


def test_runaway_output_is_stopped_and_cut_short(tmp_path):
    result, seconds = run(tmp_path, "while True:\n    print('again')\n", 'again\n', timeout=30)
    observed = result['observed'].replace('~', '')
    assert not result['passed']
    assert seconds < 20
    assert 'printed more than 100000 characters' in observed
    assert len(observed) < MAX_REPORTED_OUTPUT + 1000


def test_nothing_is_left_behind_after_a_timeout(tmp_path):
    real_print, real_input = builtins.print, builtins.input
    run(tmp_path, "while True:\n    pass\n", 'done\n', timeout=0.5)
    assert builtins.print is real_print
    assert builtins.input is real_input
    # A late exception from the watchdog would land here
    deadline = time.time() + 1.5
    while time.time() < deadline:
        pass


def test_timeout_comes_from_the_environment(tmp_path, monkeypatch):
    monkeypatch.setenv(SCRIPT_TIMEOUT_ENV, '1')
    result, seconds = run(tmp_path, "while True:\n    pass\n", 'done\n')
    assert seconds < 5
    assert 'did not finish within 1 seconds' in result['observed'].replace('~', '')


def test_a_script_that_finishes_in_time_is_unaffected(tmp_path):
    result, _ = run(tmp_path, "import time\ntime.sleep(0.2)\nprint('done')\n", 'done\n', timeout=5)
    assert result['passed'], result['observed']


def test_exit_ends_the_script_without_an_error(tmp_path, capsys):
    for call in ('sys.exit()', 'sys.exit(0)', 'sys.exit(1)', 'exit()', 'raise SystemExit'):
        result, _ = run(tmp_path, f"import sys\nprint('before')\n{call}\nprint('after')\n", 'before\n')
        assert result['passed'], (call, result['observed'])

    result, _ = run(tmp_path, "import sys\nprint('before')\nsys.exit('goodbye')\n", 'before\n')
    assert result['passed'], result['observed']
    assert 'goodbye' in capsys.readouterr().err


def test_exit_in_a_dialog_script_leaves_the_other_tests_running(tmp_path):
    (tmp_path / 'student.py').write_text("import sys\nprint('before')\nsys.exit(1)\n")
    (tmp_path / 'expected.txt').write_text('before\n')
    (tmp_path / 'test_generated.py').write_text(
        "from byu_pytest_utils import dialog\n\n"
        "@dialog('expected.txt', 'student.py')\n"
        "def test_script():\n"
        "    pass\n\n"
        "def test_other():\n"
        "    pass\n"
    )
    result = subprocess.run(
        [sys.executable, '-m', 'pytest', 'test_generated.py', '-q', '-p', 'no:randomly', '-p', 'no:cacheprovider'],
        cwd=tmp_path, capture_output=True, text=True,
    )
    assert 'INTERNALERROR' not in result.stdout + result.stderr
    assert '2 passed' in result.stdout, result.stdout + result.stderr
