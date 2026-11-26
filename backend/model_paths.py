"""Portable model configuration, separate from the user's SQLite settings."""
import json
import os
from pathlib import Path
import tempfile
from .storage import DATA

ROOT = Path(__file__).resolve().parents[1]
CONFIG = DATA / 'models.json'
CATALOG = json.loads((Path(__file__).with_name('model_catalog.json')).read_text(encoding='utf-8'))['models']
MODELS = {item['id']: item for item in CATALOG}
DEFAULT_ACTIVE = {item['role']: item['id'] for item in CATALOG}
CLOUD_MODELS = ('profile', 'qwen/qwen3.6-27b', 'openai/gpt-oss-120b')


def configuration():
    defaults = {'directory': 'models', 'active': dict(DEFAULT_ACTIVE), 'onboarding_done': False, 'cloud_model': 'profile'}
    if not CONFIG.exists():
        return defaults, ''
    try:
        saved = json.loads(CONFIG.read_text(encoding='utf-8'))
        if (not isinstance(saved, dict) or set(saved) - set(defaults)
                or not isinstance(saved.get('directory'), str) or not saved['directory'].strip()
                or not isinstance(saved.get('active'), dict)
                or saved.get('cloud_model', 'profile') not in CLOUD_MODELS
                or type(saved.get('onboarding_done', False)) is not bool):
            raise ValueError()
        directory = Path(saved['directory'])
        if not directory.is_absolute() and (directory == Path('.') or '..' in directory.parts):
            raise ValueError()
        for role, value in saved['active'].items():
            if role not in DEFAULT_ACTIVE or (value is not None and (value not in MODELS or MODELS[value]['role'] != role)):
                raise ValueError()
        defaults.update(saved)
        defaults['active'] = dict(DEFAULT_ACTIVE, **saved['active'])
        return defaults, ''
    except (OSError, ValueError, TypeError):
        return defaults, 'Конфигурация моделей повреждена. Используется каталог models. Выберите каталог и сохраните настройки заново.'


def directory():
    config, _ = configuration()
    value = Path(config['directory'])
    return (value if value.is_absolute() else ROOT / value).resolve()


def selected(role):
    config, _ = configuration()
    ident = config['active'][role]
    return MODELS.get(ident)


def save(config):
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    path = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=CONFIG.parent,
                                         prefix='.models-', suffix='.tmp', delete=False) as stream:
            path = Path(stream.name)
            json.dump(config, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(path, CONFIG)
    finally:
        if path:
            path.unlink(missing_ok=True)


def present(item, base=None):
    base = base or directory()
    try:
        return all((base / entry['path']).is_file() and (base / entry['path']).stat().st_size == entry['size']
                   for entry in item['files'])
    except OSError:
        return False


def runtime_values():
    """Apply active choices without writing user settings or loading a model."""
    import sys
    from .legacy import core
    for role, attribute in (('llm', 'MODEL'), ('vision', 'VISION_MODEL')):
        item = selected(role)
        setattr(core, attribute, item['tag'] if item else '__voxen_disabled__')
    audio = sys.modules.get('audio_local')
    if audio is not None:
        item = selected('stt')
        target = directory() / ('whisper-small' if item else '.disabled-stt')
        if getattr(audio, 'MODEL_DIRECTORY', None) != target:
            audio._model = None
        audio.MODEL_DIRECTORY = target
    retrieval = sys.modules.get('retrieval_local')
    if retrieval is not None:
        for role, attribute in (('embedding', 'EMBED_MODEL'), ('reranker', 'RERANK_MODEL')):
            item = selected(role)
            tag = item['tag'] if item else '__voxen_disabled__'
            if getattr(retrieval, attribute) != tag:
                retrieval._query_cache.clear()
            setattr(retrieval, attribute, tag)
