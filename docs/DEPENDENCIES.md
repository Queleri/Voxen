# Зависимости Voxen

Внутренний portable-кандидат включает официальный CPython 3.13.17 с Tcl/Tk, pywebview, Python.NET, NumPy, Pillow, CTranslate2, faster-whisper, ONNX Runtime, PyAudioWPatch и необходимые транзитивные пакеты. В requirements.lock.txt закреплены 34 Python-пакета и хеши публичных артефактов; SHA-256 файлов поставки — в licenses/runtime-files.json и RUNTIME_MANIFEST.json. Источники бинарных компонентов закреплены в licenses/runtime-sources.json. Node, Vite и TypeScript нужны разработчику, пользователь их не устанавливает. Инструментальный artifact_tool_v2 и не используемые приложением библиотеки исключены из поставки. Публичное распространение кандидата пока не одобрено: [LICENSING.md](LICENSING.md).

Ollama и llama.cpp находятся в runtime/ollama. Приложение запускает собственные локальные процессы на свободных портах, не использует внешнюю службу и не меняет глобальную конфигурацию Ollama. Для локальных моделей используется единый backend/model_catalog.json с закреплёнными источниками, версиями, размерами и SHA-256.

Whisper Small: CTranslate2, около 464 MiB; Qwen3 Reranker 0.6B Q8_0: около 610 MiB; Qwen3 Embedding 0.6B Q8_0: около 610 MiB; Qwen3 4B Instruct 2507 Q4_K_M: около 2.33 GiB; Qwen2.5-VL 7B Q4_K_M: около 5.56 GiB. Точный размер и рекомендации RAM показываются менеджером. Эти веса не входят в portable-архив или исходники.

Основной интерфейс — React/WebView2. Tk/Tcl остаются только внутренней зависимостью выбора области экрана в отдельном helper-процессе; исторического Tkinter-приложения в пользовательской поставке нет. Windows OCR использует системный языковой пакет.

Системные требования: Windows x64, .NET Framework 4.8, Edge WebView2 Runtime, драйверы звука; для GPU — подходящий драйвер. Системные библиотеки не копируются с компьютера разработчика. Установка без моделей поддерживается.

Лицензии и корректные сведения об авторстве сохранены в [LICENSES.md](LICENSES.md), docs/licenses, runtime/python и runtime/ollama/lib/ollama. Условия сторонних runtime и CUDA требуют финальной проверки фактической публичной поставки.


Профиль runtime: faster-whisper 1.2.1+voxen.1 — минимальное MIT-изменение официального hash-locked 1.2.1 для входного NumPy audio. Патч меняет только lazy import файлового PyAV-декодера и metadata/RECORD; код распознавания не изменён. PyAV/FFmpeg и python-docx/lxml исключены из продуктового allowlist. Основные msvcp140/vcruntime140/concrt140 исключены; три Microsoft vccorlib140.dll в CUDA/Vulkan-каталогах остаются нерешённым исключением. DOCX читает backend/docx_text.py через defusedxml; сохранены текст абзацев, ссылки, табуляция и семантика таблиц прежнего импортера. Неиспользуемый @playwright/test убран из frontend dev dependencies; текущие native-тесты используют WebView2. React, react-dom и lucide-react реально используются. Tcl/Tk нужен только для selector helper и OCR QA target; удалять его нельзя.

Служебный Silero VAD v6 ONNX (1 245 151 байт) остаётся явной зависимостью аудиодвижка; его upstream MIT notice включён отдельно. «Без моделей» означает отсутствие пяти отдельно загружаемых Whisper/Qwen ролей, а не отсутствие этого встроенного VAD-ресурса библиотеки. В исходном ZIP ONNX нет.
