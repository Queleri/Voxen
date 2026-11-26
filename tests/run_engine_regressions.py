"""Current engine tests; never extract or import historical application windows."""
import sys
import unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
names=sys.argv[1:]
suite=(unittest.defaultTestLoader.loadTestsFromNames(names) if names else
       unittest.defaultTestLoader.discover(str(ROOT/'tests/engine'),pattern='test_*.py',top_level_dir=str(ROOT)))
result=unittest.TextTestRunner(verbosity=2).run(suite)
if any(n in sys.modules for n in ('app','app_v2','app_v3','app_v4','customtkinter','tkinter')):
    raise RuntimeError('An obsolete GUI was imported by the production engine suite.')
raise SystemExit(not result.wasSuccessful())
