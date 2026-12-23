# Privacy and release boundary

This repository is a clean-room reference edition with newly authored, synthetic fixtures. Do not copy private benchmark tasks, transcripts, result logs, prompts, personal identifiers, production paths, credentials or Git history into it. Do not use it as a place to store real user data.

- The only bundled task inputs are the two synthetic JSON fixture files under `fixtures/`.
- Local runs read a strict response format and produce a local JSON report. The included package does not call a network or invoke an external tool.
- Responses and measurements from real runs stay local. Review them before any sharing; the repository is not a place for private run logs.
- The demo response data is produced from the synthetic fixtures; it is not a recorded private model response.
- An independent release review should inspect the complete candidate archive, not just the README or current tracked paths. Check filenames, embedded text, fixture origins, credentials, URLs, comments, generated artifacts, dependency metadata and commit history. Release a new repository only after that review and explicit publication approval.
- A scanner cannot prove the absence of every private detail. The primary privacy control is not importing private source data in the first place.

No real email, account, calendar, customer record, work document, address or production hostname is needed to run this suite.
