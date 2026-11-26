# Сборка Voxen

Исходники содержат один frontend, один backend и один launcher. VERSION задаёт версию; frontend/package.json должен совпадать с ней. Для конечного пользователя предназначен только portable-архив с Voxen.exe.

## Входы сборки

Windows x64; .NET Framework C# compiler; официальный CPython 3.13.17 с Tcl/Tk, Node 26.13.0, pnpm 11.25.0 и Ollama 0.33.3. Python runtime lock содержит 34 зависимости и SHA-256 официальных PyPI-артефактов; frontend фиксируется pnpm-lock.yaml. Глобальная установка не требуется.

В исходный Git-репозиторий runtime, AI-веса, данные, EXE и frontend/node_modules не включаются. Сначала установите официальный Microsoft Visual C++ Redistributable x64 14.51.36247 или новее; скрипт проверит его до восстановления runtime. В новой копии только исходников восстановите публичные компоненты (скрипт откажется перезаписывать существующий runtime):

    powershell.exe -NoProfile -File .\tools\restore_runtime.ps1
    $env:PATH=(Join-Path $PWD 'runtime\node')+';'+$env:PATH
    Push-Location frontend
    ..\runtime\node\node.exe ..\runtime\node\node_modules\pnpm\bin\pnpm.cjs install --frozen-lockfile --ignore-scripts --store-dir ..\temp\pnpm-store
    Pop-Location

Python/NuGet, официальный Tcl/Tk MSI, Node, pnpm и Ollama скачиваются из публичных источников по licenses/runtime-sources.json и проверяются SHA-256. MSI используется только для административной распаковки файлов в проект, без системной установки. proxy_tools собирается из закреплённого публичного sdist через закреплённые setuptools/wheel/packaging. Python-пакеты устанавливаются с --require-hashes; скрытые копии библиотек старого окружения не используются. Node нужен только для сборки. Модели для сборки не нужны. Скрипт применяет проверенный по исходным SHA MIT patch tools/runtime_profile.py к faster-whisper 1.2.1 (локальная версия 1.2.1+voxen.1). PyAV, python-docx и lxml не устанавливаются; VC DLL из загруженных пакетов исключаются из восстановленного runtime. Затем tools/prepare_prerequisites.ps1 создаёт только локальный NumPy alias из установленного системного msvcp140.dll. Пользовательские/system файлы не удаляются; installer Microsoft не скачивается и не запускается.

Из корня исходников в PowerShell:

    & .\tools\build.ps1

Скрипт проверяет TypeScript, собирает Vite и компилирует Voxen.exe с существующей иконкой и версией. Закройте приложение перед заменой используемого EXE. Для отдельного проверяемого результата:

    & .\tools\build.ps1 -OutputPath .\build\Voxen.exe -FrontendOutputPath .\build\frontend\dist

Каталог build должен быть новым. Упаковка из той же кодовой базы:

    .\runtime\python\python.exe -I -B -X utf8 tools\release.py --build-dir .\build --output-dir .\releases\0.5.0

Собственная MIT утверждена; чистые исходники опубликованы. До завершения проверки прав распространения нативных компонентов и приёмки готовой сборки обычная упаковка намеренно останавливается. В описи остаются CUDA и три Microsoft vccorlib140.dll, которые требуют отдельного решения: [LICENSING.md](LICENSING.md). Только для внутреннего QA допустим --qa-candidate; манифест явно помечает такой архив как не готовый к публикации. Обязательные сторонние тексты должны быть полными даже для QA. Набор файлов runtime закрыт licenses/runtime-files.json; лишние инструменты разработчика не экспортируются.

Упаковщик принимает только новый каталог внутри releases. Он сразу записывает portable ZIP без моделей, ZIP исходников и release-manifest.json, не создавая вторых распакованных приложений или кодовых баз. Общие файлы backend/bootstrap/иконки проверяются на побайтовое соответствие исходникам. Веса устанавливаются через интерфейс. tools/package.py сохраняет совместимость со старым вызовом того же списка файлов без моделей.

Манифест содержит SHA-256, размеры и версию. BUILD_INPUTS.json в исходном снимке фиксирует исходники и готовые assets; RUNTIME_MANIFEST.json фиксирует runtime. Старый системный C# compiler может менять служебные PE timestamp/MVID между сборками: процедура воспроизводит код и состав, но побитовое совпадение независимо пересобранных EXE не заявляется.

## Проверки

Тесты работают из этих же исходников и с тем же runtime, без второй рабочей копии. Отдельная SQLite и конфигурация моделей задаются только внутри evidence:

    $env:VOXEN_QA_DATA_DIR='evidence/qa-run'
    $env:TEMP=(Join-Path $PWD 'temp')
    $env:TMP=$env:TEMP
    .\runtime\python\python.exe -I -B -X utf8 tests\prepare_qa.py

Подготовка создаёт только синтетические материалы, профили и историю и не перезаписывает существующую базу. Следующие команды выполняйте в той же оболочке с установленной QA-переменной. Без неё обычное приложение использует data.

    .\runtime\python\python.exe -B -X utf8 -m unittest tests.test_bridge tests.test_interview tests.test_runtime tests.test_screen tests.test_workspace tests.test_stage5b1 tests.test_models tests.test_release tests.test_qa_isolation tests.test_release_profile tests.test_docx_text
    .\runtime\python\python.exe -B -X utf8 tests\run_engine_regressions.py

Нативные проверки EXE: --smoke, --smoke-screen, --smoke-close, --smoke-workspace, --smoke-models, --smoke-visual вместе с --qa-db <existing-synthetic-database-in-evidence>. Tests и инструменты входят в исходный снимок, не в пользовательский архив. Модельный smoke создаёт отдельные метаданные QA и переиспользует неизменяемые веса через hard links; рабочие веса не переписываются. Тест удаляет только QA config и восстанавливает его по HTTPS. Синтетическая речь и контрольные суммы обработчиков находятся в tests/fixtures.

tests/run_engine_regressions.py выполняет 105 самостоятельных регрессий действующего движка без Tkinter/customtkinter, app_v2/v3/v4 и частных fixtures. 97 прежних engine-проверок сохранены по смыслу, четыре проверки старых диалогов адаптированы к Workspace/React, ещё четыре аудио/recovery-теста перенесены из v2. Тесты старых окон сохранены в частном baseline, исключены из публичных исходников и не запускаются штатной приёмкой. Частные runners требуют явный --historical-ui; они не являются проверкой актуального интерфейса.

После всех проверок удалите QA-переменную из текущей оболочки перед обычным запуском:

    Remove-Item Env:VOXEN_QA_DATA_DIR

Для создания ярлыков desktop/Start Menu используйте tools/install_shortcut.ps1. Целевой путь вычисляется от каталога скрипта, AppUserModelID совпадает с окном. Не создавайте альтернативные EXE и frontend.

Публикация готовой сборки, подпись, проверка на отдельном компьютере, физические DPI и решение по условиям сторонних SDK выполняются отдельно. Сборочные инструменты ничего не публикуют и не выполняют Git-команд.

MIT LICENSE и SECURITY.md входят в исходники; утверждённый LICENSE, NOTICE, SECURITY.md и полные notices также входят в portable. Матрица components содержит индивидуальные publication_status; unresolved записи нельзя обойти очисткой общего policy списка. cuDNN и неиспользуемые Schematron-ресурсы исключены только из продуктовой описи, build environment может содержать полный официальный wheel.


Чистый исходный архив создаётся отдельно: `runtime/python/python.exe -I -B -X utf8 tools/release.py --source-only --output-dir releases/source-only`. Проверяются LICENSE, все сторонние notices, dependency hashes, scope каждого компонента, отсутствие бинарных зависимостей и старых UI. Этот режим не разрешает упаковку portable: обычный native gate остаётся блокирующим до решения по NVIDIA. Наличие исходников не даёт права распространять самостоятельно собранные сторонние DLL без соблюдения их условий.
