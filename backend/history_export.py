"""Validate an explicit export destination and publish complete TXT files."""
import errno
import logging
import os
from pathlib import Path
import stat
import tempfile


def destination(value, root):
    path = Path(value)
    if (not path.is_absolute() or path.suffix.lower() != '.txt'
            or path.name.rstrip(' .') != path.name or path.is_reserved()
            or ':' in path.name or str(path).startswith(('\\\\?\\', '\\\\.\\'))):
        raise ValueError('Выберите допустимый абсолютный путь к файлу .txt.')
    parent = path.parent.resolve(strict=True)
    if not parent.is_dir():
        raise ValueError('Каталог для экспорта недоступен.')
    target = parent / path.name
    if target.is_relative_to(root.resolve()):
        raise ValueError('Сохраняйте экспорт за пределами папки приложения Voxen.')
    return target


def current_file(target):
    try:
        info = target.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode) or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError('Для экспорта допустим обычный файл .txt, без ссылок.')
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _write(stream, content):
    stream.write(content)
    stream.flush()
    os.fsync(stream.fileno())


def publish(target, text, expected):
    temp = None
    try:
        with tempfile.NamedTemporaryFile(mode='wb', prefix='.voxen-export-', suffix='.tmp',
                                         dir=target.parent, delete=False) as stream:
            temp = Path(stream.name)
            _write(stream, text.encode('utf-8-sig'))
        if current_file(target) != expected:
            raise ValueError('Файл изменился после выбора. Повторите экспорт и проверьте путь.')
        if expected is not None:
            os.replace(temp, target)
        elif os.name == 'nt':
            # On Windows rename fails if another process has created the target.
            os.rename(temp, target)
        else:
            os.link(temp, target)
    except FileExistsError as error:
        raise ValueError('Файл уже появился в каталоге. Выберите путь ещё раз.') from error
    except OSError as error:
        if error.errno == errno.ENOSPC or getattr(error, 'winerror', None) in (39, 112):
            message = 'Для экспорта недостаточно свободного места.'
        elif isinstance(error, PermissionError) or getattr(error, 'winerror', None) in (32, 33):
            message = 'Не удалось записать экспорт. Проверьте права доступа и закройте файл в других программах.'
        else:
            message = 'Не удалось сохранить экспорт. Проверьте, доступен ли выбранный каталог.'
        raise ValueError(message) from error
    finally:
        if temp is not None:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                logging.exception('Could not remove the temporary history export')
