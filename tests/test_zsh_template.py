"""Exercise completion setup with an isolated home and no user plugins."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


TEMPLATE = Path(__file__).resolve().parents[1] / 'config/zshrc.example'


@unittest.skipUnless(shutil.which('zsh'), 'requires zsh')
class ZshTemplateTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.env = dict(HOME=temp.name, PATH=os.environ['PATH'], REX_BLOCK='test')
        # Record the path seen by each invocation, including autoloaded calls.
        (self.home / 'compinit').write_text('print -r -- "$FPATH"\n')

    def run_template(self, inherited=None):
        env = self.env.copy()
        if inherited:
            env['FPATH'] = inherited
        output = subprocess.check_output([
            'zsh', '-dfc', 'fpath=("$HOME" $fpath); source "$1"; print -r -- "$FPATH"',
            'test', str(TEMPLATE),
        ], env=env, text=True)
        at_init, final = output.splitlines()
        return at_init, final

    def test_standalone(self):
        self.run_template()

    def test_nested_oh_my_zsh(self):
        omz = self.home / '.oh-my-zsh'
        plugin = omz / 'custom/plugins/zsh-completions/src'
        plugin.mkdir(parents=True)
        (omz / 'oh-my-zsh.sh').write_text("""
            cache=$ZSH/cache/completions
            (( ${fpath[(Ie)$cache]} )) || fpath=("$cache" $fpath)
            autoload -Uz compinit && compinit
            fpath+=("$ZSH/custom/plugins/zsh-completions/src")
        """)
        rex = self.home / '.config/rex'
        rex.mkdir(parents=True)
        (rex / 'shell.zsh').write_text(
            'plugins_dir=$HOME/.local/share/rex-shell/plugins\n'
            'fpath=("$plugins_dir/zsh-z" "$plugins_dir/zsh-completions/src" $fpath)\n')
        at_init, final = self.run_template()
        self.assertIn(str(plugin), at_init.split(':'))
        self.assertEqual(final.split(':').count(str(plugin)), 1)
        self.assertEqual(self.run_template(final), (at_init, final))
