"""Import a batch of materials with a single SQLite commit."""
import hashlib
import logging
import mimetypes
import os
from pathlib import Path
import time
import uuid

from .legacy import core

MAX_BYTES = 20 * 1024 * 1024
FORMATS = {'.txt', '.md', '.pdf', '.docx'}


def import_batch(store, paths, category, folder, policy):
    """Skip unsupported and duplicate inputs according to policy. Roll back eligible files on error."""
    originals = store.path.parent / 'originals'
    originals.mkdir(exist_ok=True)
    if originals.is_junction() or originals.is_symlink():
        raise ValueError('Каталог оригиналов должен находиться рядом с базой Voxen.')

    owned = []
    imported, skipped = [], []
    now = time.strftime('%Y-%m-%d %H:%M:%S')
    enhanced = store.get('enhanced_retrieval', '0') == '1'
    status = 'pending' if enhanced else 'ready'
    current = ''
    try:
        with store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            for value in paths:
                path = Path(value)
                current = path.name
                suffix = path.suffix.lower()
                if suffix not in FORMATS:
                    skipped.append(f'{current} (формат не поддерживается)')
                    continue
                if not path.is_file():
                    raise ValueError('Файл недоступен.')
                with path.open('rb') as source:
                    content = source.read(MAX_BYTES + 1)
                if len(content) > MAX_BYTES:
                    skipped.append(f'{current} (больше 20 МиБ)')
                    continue
                digest = hashlib.sha256(content).hexdigest()
                existing = None
                if policy != 'copy':
                    rows = db.execute('SELECT id,fingerprint,file_name FROM documents ORDER BY id')
                    by_name = None
                    for row in rows:
                        if row['fingerprint'] == digest:
                            existing = row
                            break
                        if by_name is None and (row['file_name'] or '').casefold() == current.casefold():
                            by_name = row
                    if existing is None:
                        existing = by_name
                if existing is not None and (policy == 'skip' or existing['fingerprint'] == digest):
                    skipped.append(f'{current} (дубликат)')
                    continue

                target = originals / (uuid.uuid4().hex + suffix)
                with target.open('xb') as output:
                    owned.append(target)
                    output.write(content)
                    output.flush()
                    os.fsync(output.fileno())
                text = core.extract(target)
                mime = mimetypes.guess_type(current)[0] or 'application/octet-stream'
                values = (category, path.stem, text, digest, target.name, folder, current,
                          mime, len(content), 'ready', status)
                if existing is None:
                    doc_id = db.execute(
                        'INSERT INTO documents(category,title,body,fingerprint,original_file,folder_id,'
                        'file_name,mime_type,file_size,parse_status,index_status,created_at,updated_at)'
                        ' VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)', (*values, now, now)).lastrowid
                    imported.append((doc_id, 'created'))
                else:
                    db.execute(
                        'UPDATE documents SET category=?,title=?,body=?,fingerprint=?,original_file=?,'
                        'folder_id=?,file_name=?,mime_type=?,file_size=?,parse_status=?,index_status=?,'
                        'updated_at=? WHERE id=?', (*values, now, existing['id']))
                    imported.append((existing['id'], 'updated'))
    except BaseException as error:
        # An interruption can arrive just after COMMIT. In that case, preserve
        # every original still referenced by the database.
        owned_names = {path.name for path in owned}
        referenced = owned_names
        if owned_names:
            try:
                with store.connect() as db:
                    referenced = {row['original_file'] for row in db.execute(
                        'SELECT original_file FROM documents')} & owned_names
            except Exception:
                logging.exception('Could not verify import originals after interruption')
        for path in owned:
            if path.name not in referenced:
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    logging.exception('Could not remove a rolled-back import original')
        if not isinstance(error, Exception):
            raise
        logging.warning('Material batch failed: %s', type(error).__name__)
        if referenced:
            raise ValueError('Не удалось подтвердить итог импорта. Обновите библиотеку и проверьте журнал перед повтором.') from error
        detail = str(error) if isinstance(error, ValueError) else 'Не удалось прочитать, разобрать или сохранить файл.'
        label = f' «{current}».' if current else '.'
        raise ValueError(f'Пакетный импорт отменён, материалы не изменены{label} {detail}') from error

    if imported and enhanced:
        # Existing chunks remain usable as a rollback baseline. Retrieval checks
        # source hashes before reading them, and refreshes only committed changes.
        try:
            from .runtime import load
            load()
            import retrieval_local
            retrieval_local.schedule_sync(store)
        except Exception:
            logging.exception('Could not schedule indexing after material import')
    return {'imported': imported, 'skipped': skipped}
