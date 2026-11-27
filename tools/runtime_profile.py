"""Deterministic MIT faster-whisper adaptation for Voxen's NumPy audio input.

Upstream 1.2.1 is installed from its hash-locked official wheel. Only optional
file decoding becomes lazy; transcription, VAD and inference remain unchanged.
Original SYSTRAN copyright and license remain in the distribution.
"""
import base64
import csv
import hashlib
import io
from pathlib import Path
import re

AUDIO_SHA='60a1d8638f718cbf6d245aed3e5a5aa61c1f822a0b0fe9b48a7c928d47c23909'
METADATA_SHA='b85622132a43897972924db98e024c0d40dcec19c577b1ee5640f1bc1b59aada'
VERSION='1.2.1+voxen.1'

def microsoft_runtime(name):
    name=Path(name).name.lower()
    return bool(re.fullmatch(r'(?:msvc[pr]\d+|vcruntime\d+|concrt\d+|vccorlib\d+|mfcm?\d+|vcomp\d+|vcamp\d+|atl\d+).*\.dll|(?:ucrtbase|api-ms-win-crt-.*)\.dll',name))

def omit_microsoft_runtime(runtime):
    """Only the newly restored runtime; user/system DLLs are never removed."""
    base=Path(runtime).resolve()
    for path in base.rglob('*.dll'):
        if microsoft_runtime(path.name):
            if not path.resolve().is_relative_to(base):raise ValueError('Runtime path escapes its destination.')
            path.unlink()

def sha(body):return hashlib.sha256(body).hexdigest()

def audio_patch(body):
    if sha(body)!=AUDIO_SHA:raise ValueError('Unknown faster-whisper audio source; review required.')
    text=body.decode('utf-8')
    text=text.replace('import av\n', '# Voxen modification: optional file decoder, not needed for NumPy input.\nav = None\n',1)
    text=text.replace('    resampler = av.audio.resampler.AudioResampler(',
        '    global av\n'
        '    if av is None:\n'
        '        try:\n'
        '            import av as decoder\n'
        '        except ImportError as error:\n'
        '            raise RuntimeError("This Voxen runtime accepts captured NumPy audio; file decoding requires separately licensed PyAV.") from error\n'
        '        av = decoder\n'
        '    resampler = av.audio.resampler.AudioResampler(',1)
    return text.encode('utf-8')

def metadata_patch(body):
    if sha(body)!=METADATA_SHA:raise ValueError('Unknown faster-whisper metadata; review required.')
    text=body.decode('utf-8').replace('Version: 1.2.1\n','Version: '+VERSION+'\n',1)
    text=text.replace('Requires-Dist: av>=11\n','',1)
    return text.encode('utf-8')

def apply(runtime):
    site=Path(runtime)/'python/Lib/site-packages'
    audio=site/'faster_whisper/audio.py'
    metadata=site/'faster_whisper-1.2.1.dist-info/METADATA'
    record=metadata.with_name('RECORD')
    original_audio=audio.read_bytes();original_metadata=metadata.read_bytes()
    # Validate every input before any mutation; a different wheel is not patched.
    changed_audio=audio_patch(original_audio);changed_metadata=metadata_patch(original_metadata)
    rows=list(csv.reader(io.StringIO(record.read_text(encoding='utf-8'))))
    changes={'faster_whisper/audio.py':changed_audio,
             'faster_whisper-1.2.1.dist-info/METADATA':changed_metadata}
    for row in rows:
        if row[0] in changes:
            body=changes[row[0]]
            row[1]='sha256='+base64.urlsafe_b64encode(hashlib.sha256(body).digest()).rstrip(b'=').decode()
            row[2]=str(len(body))
    output=io.StringIO(newline='');csv.writer(output,lineterminator='\n').writerows(rows)
    audio.write_bytes(changed_audio);metadata.write_bytes(changed_metadata)
    record.write_bytes(output.getvalue().encode('utf-8'))
    return {name:sha(body) for name,body in changes.items()}
