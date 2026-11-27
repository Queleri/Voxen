# Voxen — AI Desktop Workspace

English · [Русский](README.ru.md)

A free, open-source Windows desktop application for voice input, document processing, contextual AI responses, and local or cloud language models. Voxen connects speech recognition, reference materials, semantic retrieval, screen analysis, and interaction history in one React interface.

**Version 0.5.0: source code is published. An approved portable download is not available.** Binary distribution remains blocked by native-component licensing review and pending release validation. This repository does not ship an EXE, runtime, or downloadable AI-model weights. See the [distribution status](docs/LICENSING.md).

Use profiles to organize task instructions and reference documents, ask questions against selected materials, or work with captured speech and screen context. Interview preparation and assistance is one supported workflow. The current Russian-language UI still uses interview-oriented names for some session controls; this release changes the public description, not the application’s behavior.

## Features

- **Live speech input:** microphone or Windows system-audio capture through WASAPI loopback, with local Whisper transcription of detected speech segments.
- **Local and cloud LLMs:** local generation through the bundled Ollama backend, optional Groq modes, streaming responses, and stop controls.
- **Document processing:** TXT, Markdown, PDF, and DOCX import; a material library and editor with categories and folders.
- **Context and semantic search:** selected reference materials, local embeddings and reranking, and configurable retrieval settings.
- **OCR and Vision:** screen-region capture, Windows OCR, local image analysis, and global hotkeys; cloud screenshot processing has a consent flow.
- **AI profiles:** task instructions, speech vocabulary, answer style, and explicit selection of primary and shared context materials.
- **Interaction history:** persistent SQLite sessions, an answer playground with context reset, reports, export, and database backups.
- **Model management:** downloads with pause/resume, pinned SHA-256 verification, and selection of compatible models.

Cloud modes require your own API key and follow the provider’s terms and pricing. Live recognition processes speech in segments; no latency or minimum-hardware performance guarantee is claimed.

## Screenshots

Captured from the actual React + pywebview application using synthetic demonstration data. The current application UI is in Russian. These images contain no personal profiles, documents, or interview history.

**Profiles**

![Voxen AI profile configured for synthetic document analysis](docs/screenshots/profiles.png)

**Materials and reference selection**

![Voxen material library containing synthetic demo documents](docs/screenshots/materials.png)

**Questions against profile context**

![Voxen answer playground with a synthetic document question](docs/screenshots/overview.png)

## Stack and architecture

| Layer | Technology |
|---|---|
| Interface | React, TypeScript, Vite, Lucide |
| Desktop window | pywebview and Microsoft Edge WebView2 |
| Backend | Python with an explicit JavaScript bridge |
| Storage | SQLite and local original documents |
| Speech | Whisper / CTranslate2, NumPy audio, Silero VAD |
| Local AI | Ollama / llama.cpp, embedding, reranking, and Vision |
| Windows integration | WASAPI, Windows OCR, Win32 hotkeys, DPAPI |

```mermaid
flowchart LR
    Launcher[Voxen launcher] --> Window[pywebview / WebView2]
    Window <--> React[React UI]
    React <--> Bridge[Python bridge]
    Bridge --> Engine[Speech and context engine]
    Engine --> SQLite[(SQLite)]
    Engine --> Local[Whisper / Ollama / llama.cpp]
    Engine --> Windows[Audio / OCR / hotkeys]
    Engine --> Cloud[Optional cloud API]
```

There is one application interface: React. `backend/legacy` retains production business logic; it is not an older Tk application. A small isolated Tk/Tcl helper handles screen-region selection. See [ARCHITECTURE.md](ARCHITECTURE.md) for the implementation boundaries.

## System requirements

- **Windows 11 x64** is the tested platform. Other operating systems and ARM64 are not claimed as tested for this release.
- .NET Framework 4.8, Microsoft Edge WebView2 Runtime, and [Microsoft Visual C++ Redistributable x64](https://learn.microsoft.com/cpp/windows/latest-supported-vc-redist) **14.51.36247 or newer**.
- Working audio drivers and the required Windows OCR language packs.
- RAM and disk space for your selected models. The model manager displays sizes and memory estimates; performance on minimum-spec hardware is not guaranteed.
- Internet access for initial dependency/model downloads and cloud modes. Installed local workflows do not require cloud inference requests.

Whisper currently uses CPU int8. GPU acceleration depends on the model, driver, and Ollama backend. [Detailed system requirements](docs/SYSTEM_REQUIREMENTS.md).

## Build from source

Use a separate, writable folder on Windows x64. Install the system prerequisites above and review the terms of the dependencies before restoring them. The launcher uses the .NET Framework C# compiler; Python, Node, and Ollama are restored locally from pinned sources with SHA-256 verification.

From the checkout root in PowerShell:

```powershell
powershell.exe -NoProfile -File .\tools\restore_runtime.ps1
$env:PATH = (Join-Path $PWD 'runtime\node') + ';' + $env:PATH
Push-Location frontend
..\runtime\node\node.exe ..\runtime\node\node_modules\pnpm\bin\pnpm.cjs install --frozen-lockfile --ignore-scripts --store-dir ..\temp\pnpm-store
Pop-Location
& .\tools\build.ps1
.\Voxen.exe
```

Restoration refuses to overwrite an existing runtime. Global Python/npm packages and model weights are not required to compile the application. On first launch, Voxen creates an empty local database and offers model setup. The launcher checks the system Microsoft Runtime before starting Python; it does not install system software automatically. A local NumPy filename alias is created from the installed Microsoft DLL.

Building for your own use does not automatically grant redistribution rights to every downloaded native dependency. Public binary packaging remains blocked. The public profile excludes VC/UCRT DLLs, including the former VCCORLIB copies; system prerequisites remain separate. [Full build and isolated-test guide](docs/BUILD.md) · [Distribution status](docs/LICENSING.md). The detailed build guide is currently in Russian.

The [developer workflow](docs/DEVELOPMENT.md) covers isolated tests, verified build receipts and transactional app-only deployment/recovery. Private manifests and rollback copies stay outside Git. The [independent Windows checklist](docs/WINDOWS_ACCEPTANCE.md) separates real monitor scaling from browser zoom and does not claim an unperformed hardware test.

## Local and cloud models

The five downloadable model roles are not stored in Git: Whisper Small, Qwen3 Embedding, Qwen3 Reranker, Qwen3 4B, and Qwen2.5-VL 7B are installed through the existing model manager. Exact variants, sources, sizes, licenses, and hashes are pinned in the [model catalog](backend/model_catalog.json).

A small Silero VAD asset is part of the restored faster-whisper runtime under its own MIT license; it is not included in this source checkout. Cloud modes use Groq with your API key and the implemented local fallback when the required models are installed. External model availability can change; current provider settings and the code determine supported selections. [Model setup guide](docs/MODELS.md).

## Privacy

Profiles, materials, history, and original documents are stored locally. Local mode processes them on your computer. When you select cloud modes, audio, prompts, and relevant context may be sent to the provider; cloud screenshot processing requires explicit consent. Model downloads contact their listed external sources.

API keys use Windows DPAPI protection. Keep your working application folder, database, keys, and personal history exports out of public repositories. See [SECURITY.md](SECURITY.md) for reporting guidance; public issues are not a place for secrets or personal documents.

## Testing and licensing

The modular backend separates the bridge, session adapter, document/workspace operations, screen integration, storage, and model manager. The source includes automated desktop/engine regressions, TypeScript/build checks, and native React/WebView2 scenarios. Use the [build guide](docs/BUILD.md) to configure an isolated QA database. Historical Tk interfaces and their private fixtures are excluded from this repository. Independent clean-machine Windows and physical DPI acceptance remain pending.

Copyright (c) 2026 Queleri. [MIT License](LICENSE) covers code and assets the owner has authority to license. Third-party components retain their own terms: [NOTICE](NOTICE) and the [complete license index](licenses/third-party/INDEX.md). The [CUDA publisher obligations guide](docs/NVIDIA_PUBLISHER_OBLIGATIONS.md) is separate from MIT and does not accept an agreement on anyone's behalf.
