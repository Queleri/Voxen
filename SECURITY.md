# Security policy

Voxen processes captured speech, screen context and local documents. Treat the working application directory as private: it may contain API credentials, profiles, original materials and interaction history.

## Reporting a vulnerability

Use **Security → Report a vulnerability** if private vulnerability reporting is enabled. If no private channel is available, open an issue that only requests a private contact method, without exploit details, credentials, logs or personal content. No security email address or response-time commitment has been established for this release.

Include the Voxen and Windows versions, affected feature and minimal reproduction using synthetic data. Remove tokens, personal paths, materials, audio and screenshots containing private information. Never attach your working SQLite database or models directory.

## Scope and current status

Version 0.5.0 is undergoing release validation. A passing test suite does not guarantee the absence of vulnerabilities. Third-party redistribution review remains a release gate; internal QA packages are not approved public releases.

API keys remain local and use Windows protection where supported. Cloud processing requires provider credentials; screen sharing follows the application's consent flow. Local operation and model downloads do not require uploading documents or interview history.

Only use verified release artifacts and compare their SHA-256 with the release manifest. Keep system components updated through official channels. Upstream vulnerability reports should identify the exact dependency version and affected Voxen artifact.
