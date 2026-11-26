"""Validated portable preferences shared by the React UI and native shell."""
DEFAULTS={'response_mode':'Авто','pause':'1.2','enhanced_retrieval':'0','ai_provider':'local',
          'audio_device':'default_loopback','auto_scroll':'1','hotkeys_enabled':'1','screen_hotkey':'1',
          'hide_capture':'1','show_taskbar':'1','session_opacity':'1.0','always_on_top':'0'}

def values(store):
    return {key:store.get(key,default) for key,default in DEFAULTS.items()}

def validate(p):
    if set(p)-set(DEFAULTS)-{'key','clear_key'}:raise ValueError('Неизвестная настройка.')
    for key,value in p.items():
        if key=='clear_key':
            if type(value) is not bool:raise ValueError('Некорректный флаг удаления ключа.')
            continue
        if type(value) is not str:raise ValueError('Настройки должны быть строками.')
        if key in ('enhanced_retrieval','auto_scroll','hotkeys_enabled','screen_hotkey','hide_capture','show_taskbar','always_on_top') and value not in ('0','1'):
            raise ValueError('Некорректный переключатель.')
        if key=='response_mode' and value not in ('Авто','По клавишам'):raise ValueError('Неизвестный режим.')
        if key=='ai_provider' and value not in ('local','groq'):raise ValueError('Неизвестный провайдер.')
        if key in ('pause','session_opacity'):
            try:number=float(value)
            except ValueError:raise ValueError('Ожидается число.')
            low,high=(.3,5) if key=='pause' else (.35,1)
            if not low<=number<=high:raise ValueError(f'Допустимый диапазон: {low}–{high}.')
        if key=='audio_device' and value!='default_loopback' and (not value.isdecimal() or len(value)>5):raise ValueError('Некорректное устройство.')
        if key=='key' and (len(value)>300 or (value and not value.startswith('gsk_'))):raise ValueError('Некорректный ключ Groq.')

def apply_window(window,store,screen):
    from System import Action
    import ctypes
    from ctypes import wintypes
    def apply():
        window.native.Opacity=float(store.get('session_opacity','1.0'))
        window.native.ShowInTaskbar=store.get('show_taskbar','1')=='1'
        window.native.TopMost=store.get('always_on_top','0')=='1'
        if store.get('hide_capture','1')=='1':screen.initialize()
        else:
            fn=ctypes.windll.user32.SetWindowDisplayAffinity
            fn.argtypes=[wintypes.HWND,wintypes.DWORD];fn.restype=wintypes.BOOL
            ok=bool(fn(window.native.Handle.ToInt64(),0))
            screen.protection={'supported':ok,'enabled':False,'detail':'Защита отключена в настройках' if ok else 'Windows не применила настройку'}
    if window.native.InvokeRequired:window.native.Invoke(Action(apply))
    else:apply()
