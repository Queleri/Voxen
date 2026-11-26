"""Explicit audio capture; speech inference only from a local model folder."""
import re
import threading
from pathlib import Path
from core import ROOT


def devices():
    import pyaudiowpatch as p
    with p.PyAudio() as pa:
        result = [('Авто: активное устройство Windows', 'default_loopback')]
        for i in range(pa.get_device_count()):
            d = pa.get_device_info_by_index(i)
            if d['maxInputChannels'] > 0:
                prefix = 'Звук ПК' if d.get('isLoopbackDevice') else 'Микрофон'
                result.append((f"{prefix}: {d['name']}", i))
        return result


def resolve_device(pa, device_id):
    if device_id == 'default_loopback':
        return pa.get_default_wasapi_loopback()
    return pa.get_device_info_by_index(device_id)


class Recorder:
    def __init__(self):
        self.stop_event = threading.Event()

    def stop(self):
        self.stop_event.set()

    def capture(self, device_id, on_status):
        import numpy as np
        import pyaudiowpatch as p
        self.stop_event.clear()
        frames = []
        with p.PyAudio() as pa:
            d = resolve_device(pa, device_id)
            device_id = d['index']
            rate, channels = int(d['defaultSampleRate']), min(2, int(d['maxInputChannels']))
            with pa.open(format=p.paInt16, channels=channels, rate=rate, input=True,
                         input_device_index=device_id, frames_per_buffer=1024) as stream:
                on_status('Запись идёт. Нажмите «Завершить запись» после вопроса (максимум 90 секунд).')
                while not self.stop_event.is_set() and len(frames) * 1024 < rate * 90:
                    frames.append(stream.read(1024, exception_on_overflow=False))
        if not frames:
            return np.zeros(0, dtype=np.float32)
        audio = np.frombuffer(b''.join(frames), dtype=np.int16).astype(np.float32) / 32768
        audio = audio.reshape(-1, channels).mean(axis=1)
        if rate != 16000:
            audio = np.interp(np.arange(int(len(audio)*16000/rate))*rate/16000,
                              np.arange(len(audio)), audio).astype(np.float32)
        return audio


_model = None
_lock = threading.Lock()
_FILLER_TOKEN = re.compile(r'(?<!\w)(э+м*|м+(?:-м+)+|м+)(?:\s*[,.\u2026]+)?(?!\w)', re.IGNORECASE)


def normalize_speech_fillers(text):
    """Remove only standalone hesitation tokens, never matching inside normal words."""
    raw=str(text or '')
    removed=[]
    def discard(match):
        removed.append(match.group(1))
        return ' '
    normalized=_FILLER_TOKEN.sub(discard,raw)
    normalized=re.sub(r'\s+([,.;:!?\u2026])',r'\1',normalized)
    normalized=' '.join(normalized.split()).strip()
    if removed and raw.lstrip()[:1].isupper() and normalized[:1].islower():
        normalized=normalized[:1].upper()+normalized[1:]
    return normalized,removed


def _suspicious_transcript(text,duration,avg_logprob=0,no_speech=0,rejected=False):
    """Select the rare fragments that justify a second pass through the loaded model."""
    words=re.findall(r'\w+',str(text or '').lower(),re.UNICODE)
    if not words:return 'empty_transcript_after_speech' if duration>=.5 else ''
    if len(words)==1 and duration>=2.5 and (avg_logprob<-.75 or no_speech>.45):
        return 'short_transcript_for_audio'
    if len(words)>=3 and len(set(words))==1:return 'repeated_tokens'
    return ''

def _cloud_retry_reason(text,duration):
    """Request a local second opinion only for visibly incomplete cloud ASR."""
    words=re.findall(r'\w+',str(text or '').lower(),re.UNICODE)
    if not words:return 'cloud_stt_empty'
    if len(words)>=3 and len(set(words))==1:return 'cloud_repeated_tokens'
    if duration>=3 and len(words)<=1:return 'short_transcript_for_audio'
    if duration>=5 and len(words)/duration<.45:return 'sparse_transcript_for_audio'
    return ''


def _prefer_local_transcript(cloud_text,local_text,logprob,no_speech,store):
    """Keep cloud ASR unless the local alternative has clearer evidence."""
    if not local_text or logprob<=-1.3 or no_speech>=.75:return False
    if not cloud_text:return True
    cloud_words=re.findall(r'\w+',cloud_text.lower(),re.UNICODE)
    local_words=re.findall(r'\w+',local_text.lower(),re.UNICODE)
    if len(local_words)>=len(cloud_words)+2 and logprob>-.9:return True
    if len(local_words)<len(cloud_words):return False
    terms=(store.active_profile() or {}).get('stt_terms',[]) if store is not None else []
    cloud_hits=sum(term.lower() in cloud_text.lower() for term in terms if len(term)>2)
    local_hits=sum(term.lower() in local_text.lower() for term in terms if len(term)>2)
    return local_hits>cloud_hits and logprob>-.85


def transcribe(audio, store=None, diagnostics=None):
    global _model
    import numpy as np
    duration=len(audio)/16000 if audio is not None else 0
    if len(audio) < 4000:
        if diagnostics:diagnostics('audio_too_short',duration)
        return ''
    if np.max(np.abs(audio)) < .002:
        if diagnostics:diagnostics('audio_level_too_low',duration)
        return ''
    provider = store.get('ai_provider', 'local') if store is not None else 'local'
    quality = store.get('quality_mode','accurate' if provider=='groq' else 'local') if store is not None else 'local'
    cloud_candidate=''; cloud_retry_reason=''
    if store is not None and quality != 'local':
        import cloud_groq
        if cloud_groq.api_key(store) and not store.get('groq_blocked', ''):
            try:
                cloud_text = cloud_groq.transcribe(store, audio)
                if cloud_text is not None:
                    if not str(cloud_text).strip() and diagnostics:
                        diagnostics('cloud_stt_empty',duration)
                    raw_text=str(cloud_text).strip()
                    cloud_text,fillers_removed=normalize_speech_fillers(raw_text)
                    if fillers_removed and diagnostics:
                        diagnostics('filler_cleanup',duration,{'raw_transcript':raw_text,
                                    'normalized_transcript':cloud_text,'fillers_removed':fillers_removed})
                    cloud_retry_reason=_cloud_retry_reason(cloud_text,duration)
                    if not cloud_retry_reason or (raw_text and not cloud_text):
                        if diagnostics:diagnostics('stt_result',duration,{'raw_transcript':raw_text,
                            'normalized_transcript':cloud_text,'fillers_removed':fillers_removed,
                            'stt_retry_used':False,'stt_retry_reason':'','stt_source':'groq'})
                        return cloud_text
                    cloud_candidate=cloud_text
            except Exception as error:
                store.set('last_cloud_error', str(error)); store.set('groq_blocked', str(error))
    folder = globals().get('MODEL_DIRECTORY', ROOT / 'models' / 'whisper-small')
    if not (folder / 'model.bin').exists():
        raise RuntimeError('Установите и активируйте Whisper Small в разделе «Модели» либо выберите облачный профиль.')
    with _lock:
        if _model is None:
            from faster_whisper import WhisperModel
            _model = WhisperModel(str(folder), device='cpu', compute_type='int8', cpu_threads=6,
                                  local_files_only=True)
        from core import transcription_prompt
        prompt=(transcription_prompt(store) if store is not None else
                'Русское профессиональное собеседование.')
        def run_pass(beam_size,vad_filter):
            segments,_=_model.transcribe(audio,language='ru',beam_size=beam_size,vad_filter=vad_filter,
                                         condition_on_previous_text=False,initial_prompt=prompt)
            accepted=[]; rejected=[]; probabilities=[]
            for segment in segments:
                no_speech=float(getattr(segment,'no_speech_prob',0) or 0)
                log_probability=float(getattr(segment,'avg_logprob',0) or 0)
                value=segment.text.strip()
                if value and no_speech<.75 and log_probability>-1.4:
                    accepted.append(value); probabilities.append((no_speech,log_probability))
                elif value:rejected.append((no_speech,log_probability))
            avg_logprob=(sum(value[1] for value in probabilities)/len(probabilities) if probabilities else -2)
            max_no_speech=max((value[0] for value in probabilities),default=1)
            return ' '.join(accepted).strip(),rejected,avg_logprob,max_no_speech
        text,rejected,avg_logprob,no_speech=run_pass(2,True)
        retry_reason=_suspicious_transcript(text,duration,avg_logprob,no_speech,bool(rejected))
        retry_used=bool(retry_reason)
        if retry_used:
            retry_text,retry_rejected,retry_logprob,retry_no_speech=run_pass(5,False)
            old_words=len(re.findall(r'\w+',text,re.UNICODE)); new_words=len(re.findall(r'\w+',retry_text,re.UNICODE))
            if retry_text and retry_logprob>-1.3 and retry_no_speech<.75 and (not text or new_words>old_words):
                text,rejected,avg_logprob,no_speech=retry_text,retry_rejected,retry_logprob,retry_no_speech
        stt_source='local'
        if cloud_retry_reason:
            retry_used=True
            retry_reason=cloud_retry_reason if not retry_reason else cloud_retry_reason+'+'+retry_reason
            if cloud_candidate:
                if _prefer_local_transcript(cloud_candidate,text,avg_logprob,no_speech,store):
                    stt_source='local_second_opinion'
                else:
                    text=cloud_candidate; stt_source='groq_after_comparison'
        # faster-whisper already calculates these values. Reuse them to discard
        # low-confidence/no-speech fragments without another model or diarization.
        if not text and diagnostics:
            reason='stt_low_confidence_or_no_speech' if rejected else 'stt_no_segments'
            diagnostics(reason,duration)
        raw_text=text
        text,fillers_removed=normalize_speech_fillers(raw_text)
        if fillers_removed and diagnostics:
            diagnostics('filler_cleanup',duration,{'raw_transcript':raw_text,
                        'normalized_transcript':text,'fillers_removed':fillers_removed})
        replacements = {
            'документой оборотом': 'документооборотом',
            'документом оборотом': 'документооборотом',
            'документо оборотом': 'документооборотом',
        }
        for wrong, right in replacements.items():
            text = text.replace(wrong, right).replace(wrong.capitalize(), right.capitalize())
        if diagnostics:diagnostics('stt_result',duration,{'raw_transcript':raw_text,
                    'normalized_transcript':text,'fillers_removed':fillers_removed,
                    'stt_retry_used':retry_used,'stt_retry_reason':retry_reason,
                    'stt_source':stt_source})
        return text


def download():
    from huggingface_hub import snapshot_download
    snapshot_download('Systran/faster-whisper-small', local_dir=str(ROOT / 'models' / 'whisper-small'),
                      allow_patterns=['model.bin', 'config.json', 'tokenizer.json', 'vocabulary.txt', 'preprocessor_config.json'])
