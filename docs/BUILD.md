# Сборка Voxen

Исходники содержат один frontend, один backend и один launcher. VERSION задаёт версию; frontend/package.json должен совпадать с ней. Для конечного пользователя предназначен только portable-архив с Voxen.exe.

## Входы сборки

Windows x64; .NET Framework C# compiler; официальный CPython 3.13.17 с Tcl/Tk, Node 26.13.0, pnpm 11.25.0 и Ollama 0.33.3. Python runtime lock содержит 34 зависимости и SHA-256 официальных PyPI-артефактов; frontend фиксируется pnpm-lock.yaml. Глобальная установка не требуется.

В исходный Git-репозиторий runtime, AI-веса, данные, EXE и frontend/node_modules не включаются. Сначала установите официальный Microsoft Visual C++ Redistributable x64 14.51.36247 или новее; скрипт проверит его до восстановления runtime. В новой копии только исходников восстановите публичные компоненты (скрипт откажется перезаписывать существующий runtime):

Восстановление Ollama получает в том числе CUDA-компоненты под отдельными условиями. До запуска команды прочитайте [применимые соглашения и обязанности](NVIDIA_PUBLISHER_OBLIGATIONS.md) и самостоятельно решите, допустимо ли их получение/использование для вас. Скрипт не принимает соглашения за пользователя; доступность исходников не разрешает распространение SDK.

    powershell.exe -NoProfile -File .\tools\restore_runtime.ps1
    $env:PATH=(Join-Path $PWD 'runtime\node')+';'+$env:PATH
    Push-Location frontend
    ..\runtime\node\node.exe ..\runtime\node\node_modules\pnpm\bin\pnpm.cjs install --frozen-lockfile --ignore-scripts --store-dir ..\temp\pnpm-store
    Pop-Location

Python/NuGet, официальный Tcl/Tk MSI, Node, pnpm и Ollama скачиваются из публичных источников по licenses/runtime-sources.json и проверяются SHA-256. MSI используется только для административной распаковки файлов в проект, без системной установки. proxy_tools собирается из закреплённого публичного sdist через закреплённые setuptools/wheel/packaging. Python-пакеты устанавливаются с --require-hashes; скрытые копии библиотек старого окружения не используются. Node нужен только для сборки. Модели для сборки не нужны. Скрипт применяет проверенный по исходным SHA MIT patch tools/runtime_profile.py к faster-whisper 1.2.1 (локальная версия 1.2.1+voxen.1). PyAV, python-docx и lxml не устанавливаются; VC DLL из загруженных пакетов исключаются из восстановленного runtime. Затем tools/prepare_prerequisites.ps1 создаёт только локальный NumPy alias из установленного системного msvcp140.dll. Пользовательские/system файлы не удаляются; installer Microsoft не скачивается и не запускается.

Из корня исходников в PowerShell:

    & .\tools\build.ps1

При использовании уже проверенных локальных build tools можно передать `-RuntimeDir <runtime-folder>`: скрипт читает Python/Node оттуда и не устанавливает глобальные пакеты. Программный runtime рабочей установки этим параметром не обновляется. В каталоге результата создаётся `DEPLOY_BUILD.json`: исходный commit, признак чистого Git tree, SHA входов и compiled outputs. Сборка из ZIP или dirty checkout допустима для разработки, но не получает аттестацию, требуемую deployment-инструментом.

Скрипт проверяет TypeScript, собирает Vite и компилирует Voxen.exe с существующей иконкой и версией. Закройте приложение перед заменой используемого EXE. Для отдельного проверяемого результата:

    & .\tools\build.ps1 -OutputPath .\build\Voxen.exe -FrontendOutputPath .\build\frontend\dist

Каталог build должен быть новым. Упаковка из той же кодовой базы:

    .\runtime\python\python.exe -I -B -X utf8 tools\release.py --build-dir .\build --output-dir .\releases\0.5.0

Собственная MIT утверждена; чистые исходники опубликованы. Обычная публичная упаковка останавливается до решения по CUDA и завершения приёмки: [LICENSING.md](LICENSING.md). Три vccorlib140.dll исключены из публичного runtime profile вместе с остальными VC/UCRT DLL; системный Microsoft Runtime остаётся внешним prerequisite. Локальный NumPy alias не экспортируется. WebView2 SDK и ONNX Runtime сохраняются под их собственными разрешающими лицензиями. Только для внутреннего QA допустим --qa-candidate; манифест явно помечает такой архив как не готовый к публикации. Обязательные сторонние тексты должны быть полными даже для QA. Набор файлов runtime закрыт licenses/runtime-files.json; лишние инструменты разработчика не экспортируются.

Упаковщик принимает только новый каталог внутри releases. Он сразу записывает portable ZIP без моделей, ZIP исходников и release-manifest.json, не создавая вторых распакованных приложений или кодовых баз. Общие файлы backend/bootstrap/иконки проверяются на побайтовое соответствие исходникам. Веса устанавливаются через интерфейс. tools/package.py сохраняет совместимость со старым вызовом того же списка файлов без моделей.

Манифест содержит SHA-256, размеры и версию. BUILD_INPUTS.json в исходном снимке фиксирует исходники и готовые assets; RUNTIME_MANIFEST.json фиксирует runtime. Старый системный C# compiler может менять служебные PE timestamp/MVID между сборками: процедура воспроизводит код и состав, но побитовое совпадение независимо пересобранных EXE не заявляется.

## Проверки

Тесты работают из этих же исходников и с тем же runtime, без второй рабочей копии. Отдельная SQLite и конфигурация моделей задаются только внутри evidence:

    $env:VOXEN_QA_DATA_DIR='evidence/qa-run'
    $env:TEMP=(Join-Path $PWD 'temp')
    $env:TMP=$env:TEMP
    .\runtime\python\python.exe -I -B -X utf8 tests\prepare_qa.py

Подготовка создаёт только синтетические материалы, профили и историю и не перезаписывает существующую базу. Следующие команды выполняйте в той же оболочке с установленной QA-переменной. Без неё обычное приложение использует data.

    .\runtime\python\python.exe -B -X utf8 -m unittest tests.test_bridge tests.test_interview tests.test_runtime tests.test_screen tests.test_workspace tests.test_stage5b1 tests.test_models tests.test_release tests.test_qa_isolation tests.test_release_profile tests.test_docx_text tests.test_deploy
    .\runtime\python\python.exe -B -X utf8 tests\run_engine_regressions.py

Нативные проверки EXE: --smoke, --smoke-screen, --smoke-close, --smoke-workspace, --smoke-models, --smoke-visual вместе с --qa-db <existing-synthetic-database-in-evidence>. Tests и инструменты входят в исходный снимок, не в пользовательский архив. Модельный smoke создаёт отдельные метаданные QA и переиспользует неизменяемые веса через hard links; рабочие веса не переписываются. Тест удаляет только QA config и восстанавливает его по HTTPS. Синтетическая речь и контрольные суммы обработчиков находятся в tests/fixtures.

tests/run_engine_regressions.py выполняет 105 самостоятельных регрессий действующего движка без Tkinter/customtkinter, app_v2/v3/v4 и частных fixtures. 97 прежних engine-проверок сохранены по смыслу, четыре проверки старых диалогов адаптированы к Workspace/React, ещё четыре аудио/recovery-теста перенесены из v2. Тесты старых окон сохранены в частном baseline, исключены из публичных исходников и не запускаются штатной приёмкой. Частные runners требуют явный --historical-ui; они не являются проверкой актуального интерфейса.

После всех проверок удалите QA-переменную из текущей оболочки перед обычным запуском:

    Remove-Item Env:VOXEN_QA_DATA_DIR

Для создания ярлыков desktop/Start Menu используйте tools/install_shortcut.ps1. Целевой путь вычисляется от каталога скрипта, AppUserModelID совпадает с окном. Не создавайте альтернативные EXE и frontend.

Публикация готовой сборки, подпись, проверка на отдельном компьютере, физические DPI и решение по условиям сторонних SDK выполняются отдельно. Сборочные инструменты ничего не публикуют и не изменяют историю Git; build receipt читает commit, статус и tracked inputs. [Порядок разработки и обновления](DEVELOPMENT.md), [приёмка на другом Windows-компьютере](WINDOWS_ACCEPTANCE.md).

MIT LICENSE и SECURITY.md входят в исходники; утверждённый LICENSE, NOTICE, SECURITY.md и полные notices также входят в portable. Матрица components содержит индивидуальные publication_status; unresolved записи нельзя обойти очисткой общего policy списка. cuDNN и неиспользуемые Schematron-ресурсы исключены только из продуктовой описи, build environment может содержать полный официальный wheel.


Чистый исходный архив создаётся отдельно: `runtime/python/python.exe -I -B -X utf8 tools/release.py --source-only --output-dir releases/source-only`. Проверяются LICENSE, все сторонние notices, dependency hashes, scope каждого компонента, отсутствие бинарных зависимостей и старых UI. Этот режим не разрешает упаковку portable: обычный native gate остаётся блокирующим до решения по NVIDIA. Наличие исходников не даёт права распространять самостоятельно собранные сторонние DLL без соблюдения их условий.

## Локальное развёртывание для разработчика

`tools/deploy.py` и тонкая оболочка `tools/deploy.ps1` реализуют code-only обновление. Это developer tooling, а не автоматический updater пользовательского приложения. Сценарии работают только с точным manifest SHA-256 и не выполняют Git push, downloads или публикацию Releases.

- `plan`: чистый Git commit, проверенный build receipt, точный baseline установленного приложения, проверка runtime/схемы и подготовка частного staging вне checkout. Каталог приложения не меняется.
- `validate`: проверка staged/installed SHA. Для manifest с явным QA root выполняется полный apply/probe в этой QA-установке. Для production manifest это только проверка целостности без изменения target; native QA должна быть выполнена отдельно.
- `apply`: подтверждённый manifest SHA, проверенный старый app-набор, резерв, журнал, launch gate, замены файлов и native probe. При ошибке выполняется откат программных файлов.
- `rollback`: проверка резервных app SHA и совместимости схемы, возврат программных файлов; пользовательская БД никогда не подменяется старой копией.
- `recover`: восстановление прерванной транзакции по реальным SHA, включая случай сбоя между заменой и записью журнала. Повторный вызов завершённой операции безопасен.

Полный CLI: `python -I -B -X utf8 tools/deploy.py --help`. Для PS-оболочки явно укажите существующий Python через `-Python`; остальные аргументы передаются той же программе.

В write-set допускаются только app-файлы и согласованные публичные документы. `data`, `models`, `backups`, runtime и приватные директории запрещены. Незнакомые app-файлы, hot SQLite journals, изменения dependency/schema/runtime baseline, небезопасные пути, активный процесс или недостаток места останавливают обновление. База проверяется в read-only immutable режиме; code-only инструмент не выполняет checkpoint или миграцию.

Launcher удерживает installation mutex при обычном запуске и проверяет `.voxen-deploying` до Python. QA-доступ требует отдельного каталога evidence, одноразового токена и активной транзакции; токен не записывается в manifest. Старый launcher при первом переходе закрывается от нового запуска Windows sharing gate и безопасным rename перед установкой защищённого EXE.

Native probe находится во внешнем `tests/native_deploy.py`, а не в portable. Он запускает настоящий React/bridge и дважды штатный EXE на synthetic SQLite. Собственные QA-процессы принадлежат kill-on-close Windows job и не должны удерживать файлы после timeout. Сбой rollback оставляет marker и журнал; приватные данные не восстанавливаются молча. Старый программный набор и staging сохраняются для разбора.

Несколько файлов Windows не заменяет одной атомарной операцией. Защита состоит из блокировки запуска, отдельных атомарных записей, резервов, журнала и проверки результата. Это не гарантия от физического отказа диска. Автоматические source-only/transaction проверки не заменяют независимую Windows/GPU/DPI приёмку portable и не отменяют условия NVIDIA/Microsoft.
