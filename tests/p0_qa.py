"""Prepare an isolated native-smoke database and verify persistence across processes."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.bridge import Bridge
from backend.storage import DB, ROOT

MATERIAL_NAME = 'P0 QA · материал после перезапуска'
MATERIAL_BODY = 'Тестовый материал для проверки сохранения в изолированной QA-базе.'
PROFILE_NAME = 'P0 QA · профиль после перезапуска'
QUESTION = 'P0 QA · сохранённый вопрос?'
ANSWER = 'P0 QA · сохранённый ответ.'


def prepare(path):
    if not DB.is_file():
        raise FileNotFoundError('Локальная база Voxen не найдена.')
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('xb'):
        pass
    with closing(sqlite3.connect(DB.as_uri() + '?mode=ro', uri=True)) as source:
        with closing(sqlite3.connect(path)) as target:
            source.backup(target)
    print(f'QA-копия создана: {path}')


def seed(path):
    manifest = path.parent / 'persistence-manifest.json'
    if manifest.exists():
        raise FileExistsError('Проверочные записи уже созданы.')
    api = Bridge(path)
    material_id = api._store.save_doc('Технический банк', MATERIAL_NAME, MATERIAL_BODY)
    saved = api.save_profile({'name': PROFILE_NAME, 'role': 'QA', 'primary': [material_id]})
    if not saved['ok']:
        raise AssertionError(saved)
    profile_id = saved['data']['saved_id']
    session_id = api._store.start_session('P0 QA · тестовый источник')
    answer_id = api._store.begin_answer(QUESTION, session_id)
    api._store.update_answer(answer_id, ANSWER, 'complete')
    api._store.finish_session(session_id)
    manifest.write_text(json.dumps({'profile_id': profile_id, 'material_id': material_id,
                                    'session_id': session_id, 'answer_id': answer_id}, indent=2), encoding='utf-8')
    print(f'Проверочные записи сохранены: {manifest}')


def verify(path):
    manifest = json.loads((path.parent / 'persistence-manifest.json').read_text(encoding='utf-8'))
    api = Bridge(path)  # New Store and Bridge in a fresh Python process.
    profile = api.get_profile(manifest['profile_id'])
    material = api.get_material(manifest['material_id'])
    history = api.get_interview_history(manifest['session_id'])
    sessions = api.list_interview_history()
    checks = {
        'profile': profile['ok'] and profile['data']['name'] == PROFILE_NAME,
        'material': material['ok'] and material['data']['name'] == MATERIAL_NAME and material['data']['body'] == MATERIAL_BODY,
        'assignment': profile['ok'] and manifest['material_id'] in profile['data']['primary'],
        'history': history['ok'] and any(a['id'] == manifest['answer_id'] and a['question'] == QUESTION
                                       and a['answer'] == ANSWER and a['state'] == 'complete' for a in history['data']),
        'session': sessions['ok'] and any(s['id'] == manifest['session_id'] and s['ended'] for s in sessions['data']),
    }
    report = {'database': str(path), 'checks': checks, 'ok': all(checks.values())}
    (path.parent / 'persistence-report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False))
    if not report['ok']:
        raise AssertionError('Данные не сохранились после перезапуска процесса.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=('prepare', 'seed', 'verify'))
    parser.add_argument('--db', type=Path, required=True)
    args = parser.parse_args()
    db = args.db.resolve()
    if not db.is_relative_to((ROOT / 'evidence').resolve()) or db.suffix != '.sqlite3':
        parser.error('QA-база должна находиться внутри evidence и иметь расширение .sqlite3.')
    if args.action != 'prepare' and not db.is_file():
        parser.error('QA-база не найдена.')
    {'prepare': prepare, 'seed': seed, 'verify': verify}[args.action](db)
