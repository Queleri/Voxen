# CUDA redistribution review — pending publisher confirmation

This document is a review record, not an additional grant, legal opinion, acceptance of an agreement, or approval to publish binaries.

Sources: [CUDA 12.8.0 EULA](https://docs.nvidia.com/cuda/archive/12.8.0/eula/index.html) and [CUDA 13.0.0 EULA](https://docs.nvidia.com/cuda/archive/13.0.0/eula/index.html). Complete version-specific texts accompany this record. The exact files are pinned by licenses/runtime-files.json; they came from the official unchanged Ollama 0.33.3 archive in licenses/runtime-sources.json.

The selected CUDA folders contain cuBLAS / cuBLASLt 12 and 13 and CUDA runtime 12 (five NVIDIA DLLs). API versions previously verified were cuBLAS 12.8.3 and 13.0.0, cudart 12.8.57. Attachment A includes corresponding library families as redistributables; that listing does not waive the agreement's distribution requirements or approve unrelated SDK files. NVIDIA portions compiled into CUDA backends also retain applicable SDK terms.

Section 1.1.2 requires material additional application functionality, application access to the redistributed SDK portions, applicable sample notices, exclusion of non-redistributable developer tools, consistent downstream terms and protection of users' rights, and the stated compliance/enforcement obligations. The CUDA supplement restricts SDK use to systems with NVIDIA GPUs. The publisher must determine and confirm acceptance and fulfillment of these obligations before binary distribution. No SDK agreement has been accepted on the owner's behalf by the audit.

Voxen adds interviews, audio capture, materials, retrieval, OCR/Vision, profiles and history. The proposed payload contains runtime portions used by Voxen/Ollama; it is not a separate CUDA SDK or driver installer. The application must preserve these third-party terms and all required notices. Voxen MIT covers only owned code/assets and grants no NVIDIA rights. Windows GPU drivers remain separately installed by the user. cuDNN and developer tools are excluded. These technical facts alone are not publisher acceptance of the agreement.

Alternatives reviewed: installed CUDA requires compatible discoverable versions; moving the same libraries into a downloader does not waive terms. CPU/Vulkan substitution would need a separately validated acceleration/support change and is not silently substituted for current CUDA behavior. Pending the publisher decision, CUDA stays an explicitly blocked internal QA input; no ready public portable archive is claimed.
