"""
A script run by `dialog` may print, or ask for input, from a module it imports.
That output belongs to the dialog just as much as the script's own. (Issue #44)
"""
import builtins
import sys

from byu_pytest_utils import run_script

HELPER = '''
def show(text):
    print('helper says', text)


def ask(prompt):
    return input(prompt)


def complain(text):
    import sys
    print(text, file=sys.stderr)
'''

SCRIPT = '''
import dialog_helper_{tag}

print('script starts')
dialog_helper_{tag}.show('hello')
name = dialog_helper_{tag}.ask('Name: ')
print('script got', name)
dialog_helper_{tag}.complain('not part of the dialog')
'''


def run(tmp_path, monkeypatch, tag, expected, script=SCRIPT):
    """Run `script` beside a helper module it imports, against `expected`."""
    (tmp_path / f'dialog_helper_{tag}.py').write_text(HELPER)
    (tmp_path / 'script.py').write_text(script.format(tag=tag))
    (tmp_path / 'expected.txt').write_text(expected)
    monkeypatch.syspath_prepend(tmp_path)
    return run_script(tmp_path / 'script.py', expected_stdio=tmp_path / 'expected.txt')


def test_output_and_input_of_an_imported_module_are_captured(tmp_path, monkeypatch, capsys):
    stats = run(
        tmp_path, monkeypatch, 'captured',
        'script starts\n'
        'helper says hello\n'
        'Name: <<Ada>>\n'
        'script got Ada\n'
    )
    assert stats['stdout']['passed'], stats['stdout']['observed']

    # stderr is not part of the dialog, and still goes where it was sent
    assert 'not part of the dialog' in capsys.readouterr().err


def test_print_and_input_are_restored_after_the_script(tmp_path, monkeypatch):
    real_print, real_input = builtins.print, builtins.input
    run(tmp_path, monkeypatch, 'restored', 'script starts\n')
    assert builtins.print is real_print
    assert builtins.input is real_input


def test_print_and_input_are_restored_after_a_script_that_raises(tmp_path, monkeypatch):
    real_print, real_input = builtins.print, builtins.input
    stats = run(tmp_path, monkeypatch, 'raises', 'never\n',
                script="import dialog_helper_{tag}\nraise ValueError('boom')\n")
    assert 'boom' in stats['stdout']['observed']
    assert builtins.print is real_print
    assert builtins.input is real_input


def test_print_to_a_file_writes_the_file(tmp_path, monkeypatch):
    out = tmp_path / 'out.txt'
    stats = run(
        tmp_path, monkeypatch, 'tofile', 'done\n',
        script=f"with open(r'{out}', 'w') as f:\n"
               "    print('in the file', file=f)\n"
               "print('done')\n"
    )
    assert stats['stdout']['passed'], stats['stdout']['observed']
    assert out.read_text() == 'in the file\n'
