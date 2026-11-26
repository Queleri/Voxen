"""Production engine regressions independent of the historical UI archive."""
import importlib
from backend.runtime import load
load()
for name in ('retrieval_local','cloud_groq','global_hotkey','secret_store'):
    importlib.import_module(name)
_production=True

def model_fixture(test):
    """Presence marker only for tests that already mock the Whisper model.

    Never bypass the production readiness check or load/download real weights.
    """
    import tempfile
    from pathlib import Path
    from unittest.mock import patch
    import audio_local
    directory=tempfile.TemporaryDirectory();test.addCleanup(directory.cleanup)
    folder=Path(directory.name);(folder/'model.bin').write_bytes(b'Synthetic presence marker; model inference is mocked by the test.')
    patcher=patch.object(audio_local,'MODEL_DIRECTORY',folder,create=True)
    patcher.start();test.addCleanup(patcher.stop)
