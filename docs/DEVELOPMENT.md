# Development, testing and local updates

Edit one source checkout. Treat an installed application as a deployment target, not a second source tree. Generated QA snapshots are disposable test fixtures; keep their data and results out of Git.

## Development cycle

1. Review `git status` and make the smallest source change. Preserve third-party notices and the MIT license. Keep personal data, credentials, models, runtime, archives and transaction directories outside the source index.
2. Restore the pinned toolchain and frontend dependencies as described in [BUILD.md](BUILD.md). Use the existing runtime only for reading when passing `-RuntimeDir`; never trim or restore over a working runtime.
3. Run the applicable desktop, engine and transaction tests against a new synthetic SQLite directory under `evidence`. Build fresh React assets for frontend changes; an older compiled asset directory does not validate new TypeScript code. Native scenarios must use the same reviewed source and build.
4. Check `git diff --check`, the full staged file list, secrets, personal identifiers, relative documentation links and the source license gate. Create a normal local commit, then build from its clean tree into a new output directory. The build receipt records the commit, tracked input hashes and compiled output hashes. C# toolchain metadata prevents a claim of universally bit-identical EXE rebuilds.

For the existing test modules and native flags, see [BUILD.md](BUILD.md). For independent hardware acceptance, see [WINDOWS_ACCEPTANCE.md](WINDOWS_ACCEPTANCE.md).

## Transactional deployment

`tools/deploy.py --help` describes `plan`, `validate`, `apply`, `rollback` and `recover`. `tools/deploy.ps1 -Python <existing-python>` forwards arguments to the same tool.

- `plan` requires a clean, exact source commit, a verified build receipt, the target's reviewed app baseline and a new private transaction directory on the same volume. Take the next baseline from `after` of the last committed transaction, or `before` of a rolled-back one. Unknown app files must be reviewed, never silently adopted.
- Review the concrete write-set and manifest SHA-256 before `apply --transaction <directory> --approve <sha256>`. A previous approval does not approve arbitrary future manifests. For live targets, `validate` is read-only; it does not replace native QA.
- Apply checks space, installed/staged hashes, database schema, runtime and private data. It backs up app files, journals each replacement, blocks ordinary startup and runs a real React/bridge/EXE probe on synthetic evidence. Failure triggers app-only rollback.
- `recover` resumes an interrupted transaction by inspecting actual hashes. Do not remove a marker manually. A committed repeat apply is idempotent. A new payload needs a new plan.
- Data, models, backups and runtime are outside the write-set. Rolling back code never replaces the current user database with an old copy. Schema migrations and runtime/profile changes need a separate compatibility plan; do not bypass this guard to apply a new export profile to an older private installation.

Store manifests, journals, staging and rollback copies outside the source checkout. Run updater tooling from an interpreter outside its target when possible, and stop target app/QA processes before applying. Retain rollback artifacts until explicitly reviewed for cleanup.

## GitHub and artifacts

Publish only the reviewed source allowlist, tests and required notices. Review every staged addition; `.gitignore` is not a secret scanner. Use ordinary commits and pushes after the owner's required authorization. Never force-push or put portable ZIP/EXE/runtime/model files in Git.

Source-only export and binary publication have separate gates. An internal `--qa-candidate` archive is marked not ready for publication; it is not a workaround for SDK terms. Future approved binaries belong in GitHub Releases after licensing and independent Windows acceptance, not in the source repository. See [LICENSING.md](LICENSING.md) and [NVIDIA publisher obligations](NVIDIA_PUBLISHER_OBLIGATIONS.md).
