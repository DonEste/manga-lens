# Security

Please report vulnerabilities privately through GitHub: **Security → Report a vulnerability** in this repository. Do not
open a public issue, and do not include your token or private pages.

Only the latest version on `main` is supported.

## What manga-lens protects against

- Websites calling the local engine, reading its token or using the extension to reach your local network.
- Malformed or oversized images and requests.
- Altered downloads: models and the llama.cpp runtime are checked against pinned SHA-256 hashes.

## What it does not protect against

- Programs already running under your user account. They can read your files, including the token.
- A `config.toml` you did not write. It can select adapters from any installed Python package, so it can run code.
