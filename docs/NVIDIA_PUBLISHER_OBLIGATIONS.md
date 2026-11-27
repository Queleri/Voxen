# NVIDIA CUDA: distribution review for Voxen

**Portable distribution remains blocked. No agreement is accepted on the publisher’s behalf.** This source repository contains license documents, not CUDA binaries. The English summary below and the complete linked agreements should be read together.

## Exact candidate contents

The internal 0.5.0 candidate uses the official Ollama 0.33.3 Windows archive pinned in [runtime-sources.json](../licenses/runtime-sources.json). File sizes and SHA-256 are pinned in [runtime-files.json](../licenses/runtime-files.json).

| Location below `runtime/ollama/lib/ollama/` | Component | Identified version |
|---|---|---|
| `cuda_v12/cublas64_12.dll` | NVIDIA cuBLAS | API 12.8.3, CUDA 12.8.0 package |
| `cuda_v12/cublasLt64_12.dll` | NVIDIA cuBLASLt | Same CUDA 12.8 library family |
| `cuda_v12/cudart64_12.dll` | NVIDIA CUDA Runtime | 12.8.57 |
| `cuda_v13/cublas64_13.dll` | NVIDIA cuBLAS | API 13.0.0 |
| `cuda_v13/cublasLt64_13.dll` | NVIDIA cuBLASLt | Same CUDA 13.0 library family |
| `cuda_v12/ggml-cuda.dll`, `cuda_v13/ggml-cuda.dll` | Ollama/ggml CUDA backends | Ollama 0.33.3 build, exact SHA pins |

The backend DLLs are not themselves NVIDIA cuBLAS libraries; any incorporated SDK portions retain applicable SDK terms. cuDNN is excluded from the candidate. The NVIDIA display driver is installed separately by the user.

The three former `vccorlib140.dll` entries are Microsoft libraries, not CUDA components. They have been excluded from the public export profile, restore filters and packaging allowlist. Existing private installations are not trimmed. Their exclusion does not resolve NVIDIA's independent conditions. See the [component distribution status](LICENSING.md).

## What the CUDA agreements allow

The controlling texts are the version-specific [CUDA 12.8.0 EULA](https://docs.nvidia.com/cuda/archive/12.8.0/eula/index.html) and [CUDA 13.0.0 EULA](https://docs.nvidia.com/cuda/archive/13.0.0/eula/index.html). Section 1.1.1 grants conditional distribution rights; Supplement 2.6 lists CUDA Runtime and cuBLAS/cuBLASLt families, including versioned names. This is not permission to redistribute the entire SDK.

The reviewed agreements do not prescribe a per-copy royalty, a paid subscription, separate NVIDIA registration, or an individually signed contract for this ordinary distribution grant. This is a reading of those agreements, not confirmation that every download channel or jurisdiction is available to this publisher. [NVIDIA’s licensing overview](https://www.nvidia.com/en-us/agreements/enterprise-software/nvidia-software-licensing-overview-and-faq/) distinguishes SDK agreements from paid enterprise subscriptions. Different terms would require NVIDIA’s agreement under Supplement 2.5.

Free distribution of Voxen and MIT licensing of its own code are compatible in principle with a separately licensed proprietary SDK. MIT does not relicense CUDA or give recipients unconditional rights over NVIDIA binaries. Sections 1.1.6 and 1.2(5) preserve that boundary.

## Publisher commitments requiring a personal decision

The publisher must read both agreements in full and decide whether to accept them with the required age and authority. In practical terms:

1. Supply substantial application functionality; distribute only permitted object-code portions accessed by Voxen, rather than a standalone SDK.
2. Preserve notices, respect NVIDIA IP restrictions, avoid unsupported endorsement claims, and apply the SDK’s NVIDIA-GPU scope.
3. Provide compatible downstream terms and protect users’ privacy, security and legal rights. Preserve the required notice if modified NVIDIA sample code is distributed.
4. Supervise authorized users, remedy violations, enforce relevant downstream agreements, and notify NVIDIA in writing of known or suspected noncompliance.
5. Observe export, sanctions, destination, end-user and end-use restrictions. Confirm eligibility to receive the SDK; no publisher-location assumption is made here.
6. Understand the indemnity and critical-application provisions. On termination, stop SDK use and destroy controlled copies as required; prior compliant distributions are addressed separately in section 1.6.

Sections 1.1.2–1.1.3, 1.2 and 1.6–1.7 govern those continuing duties; Supplement 2.1–2.6 adds CUDA-specific limits. Required notices and compatible downstream conditions must accompany the eventual portable package, clearly separate from Voxen MIT. Simply including an explanatory guide is not proof that an enforceable distribution arrangement has been implemented.

## Why confirmation alone does not unlock this candidate

Publisher acceptance and fulfillment are unconfirmed. The downstream distribution terms must still be finalized and independent Windows acceptance completed. Microsoft runtime exclusion is complete in the public profile, but does not confer NVIDIA rights. No blanket “I agree” message changes these technical or legal facts. The packaging gate remains enabled and blocked.

Before a binary release, the owner must personally record the accepted agreement versions and distribution eligibility, approve the exact SDK file list, preserve its licenses/notices and provide recipients with compatible SDK terms. The owner must also arrange ongoing compliance handling and the written-notification duty. An assistant cannot make those decisions or accept the indemnity and export obligations for the owner. This is a concrete release checklist, not a request to accept anything during source publication.

Alternatives for a separate approved task are: discover compatible user-installed CUDA libraries, use an authorized official component download with explicit consent, or prepare a separately validated package without bundled CUDA portions. A downloader does not waive license duties. CPU/Vulkan changes, GPU-backend changes and SDK removal are not implemented by this documentation update. Questions requiring a different grant should go to NVIDIA using the contact in Supplement 2.5; no correspondence has been sent.
