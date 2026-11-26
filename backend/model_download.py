"""Pinned HTTPS downloads with bounded retries, Range resume and SHA-256."""
import base64
import hashlib
import http.client
import os
from pathlib import Path
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

ALLOWED_HOSTS = ('registry.ollama.ai', 'huggingface.co', 'hf.co',
                 'xethub.hf.co', 'cloudflarestorage.com', 'ollama.com')


def validate_url(url):
    parsed = urllib.parse.urlsplit(url)
    host = parsed.hostname or ''
    if (parsed.scheme != 'https' or parsed.username or parsed.password
            or parsed.port not in (None, 443)
            or not any(host == allowed or host.endswith('.' + allowed) for allowed in ALLOWED_HOSTS)):
        raise ValueError('Источник загрузки не разрешён.')


class SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, file, code, message, headers, new_url):
        validate_url(new_url)
        return super().redirect_request(request, file, code, message, headers, new_url)


def open_https(url, headers):
    validate_url(url)
    request = urllib.request.Request(url, headers=dict(headers, **{'User-Agent': 'Voxen-ModelManager/1'}))
    return urllib.request.build_opener(SafeRedirect()).open(request, timeout=15)


class TransferStopped(Exception):
    pass


def check_stop(stop):
    if stop.is_set():
        raise TransferStopped()


def digest(path, stop=None):
    value = hashlib.sha256()
    with path.open('rb') as stream:
        while chunk := stream.read(1024 * 1024):
            if stop is not None:
                check_stop(stop)
            value.update(chunk)
    return value.hexdigest()


def fetch(entry, part, stop, progress, opener=None):
    """Only return a file whose hash and size match the trusted application catalog."""
    part.parent.mkdir(parents=True, exist_ok=True)
    opener = opener or open_https
    expected = entry['size']
    if 'inline' in entry:
        check_stop(stop)
        content = base64.b64decode(entry['inline'], validate=True)
        if len(content) != expected or hashlib.sha256(content).hexdigest() != entry['sha256']:
            raise ValueError('Ошибка встроенного каталога моделей.')
        part.write_bytes(content)
        progress(expected)
        return
    for attempt in range(3):
        check_stop(stop)
        offset = part.stat().st_size if part.exists() else 0
        if offset > expected:
            part.unlink()
            offset = 0
        if offset == expected:
            if digest(part, stop) == entry['sha256']:
                progress(expected)
                return
            part.unlink()
            raise ValueError('Контрольная сумма SHA-256 не совпала. Повторите загрузку.')
        try:
            headers = {'Accept-Encoding': 'identity'}
            if offset:
                headers['Range'] = f'bytes={offset}-'
            with opener(entry['url'], headers) as response:
                status = response.status
                if status == 206:
                    match = re.fullmatch(r'bytes (\d+)-(\d+)/(\d+)', response.headers.get('Content-Range', ''))
                    if (not match or int(match[1]) != offset or int(match[3]) != expected
                            or int(match[2]) != expected - 1):
                        raise ValueError('Сервер вернул некорректный диапазон загрузки.')
                elif status == 200:
                    offset = 0
                else:
                    raise ValueError('Неподдерживаемый ответ сервера загрузки.')
                if response.headers.get('Content-Encoding', 'identity') != 'identity':
                    raise ValueError('Неожиданное сжатие файла модели.')
                with part.open('ab' if status == 206 else 'wb') as stream:
                    progress(offset)
                    while True:
                        check_stop(stop)
                        chunk = response.read(256 * 1024)
                        if not chunk:
                            break
                        offset += len(chunk)
                        if offset > expected:
                            raise ValueError('Размер файла превышает размер из каталога.')
                        stream.write(chunk)
                        progress(offset)
                    stream.flush()
                    os.fsync(stream.fileno())
            if offset != expected:
                raise http.client.IncompleteRead(b'', expected - offset)
            if digest(part, stop) != entry['sha256']:
                part.unlink()
                raise ValueError('Контрольная сумма SHA-256 не совпала. Файл не установлен.')
            return
        except urllib.error.HTTPError as error:
            error.close()
            if error.code not in (408, 429, 500, 502, 503, 504):
                raise ValueError(f'Источник модели недоступен (HTTP {error.code}).') from None
        except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.IncompleteRead):
            pass
        if attempt == 2:
            raise ValueError('Загрузка прервана после трёх попыток. Проверьте интернет и нажмите «Продолжить».')
        if stop.wait(.5 * 2 ** attempt):
            raise TransferStopped()
