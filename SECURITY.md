# Security

To report a vulnerability, use **Security → Report a vulnerability** in this repository if GitHub shows it. Otherwise open an
issue that only asks for a private contact, without any details of the problem. Never include your token or private pages.

Only the latest version on `main` is supported.

## What manga-lens protects against

- Websites calling the local engine, reading its token or using the extension to reach your local network.
- Malformed or oversized images and requests.
- Altered downloads: models and the llama.cpp runtime are checked against pinned SHA-256 hashes.
- A program that takes the engine's port while manga-lens is closed: the extension asks it to prove it knows the token
  before it sends the token or any image.
- Malicious image files from websites reaching the engine's decoders: Chrome decodes them and the engine reads PNG only.
- A page using the extension to make logged-in requests to other sites: cookies go only to the page's own site unless
  you allow more for that site.

## What it does not protect against

- Programs already running under your user account. They can read your files, including the token.
- A `config.toml` you did not write. It can select adapters from any installed Python package, so it can run code.
- Other local accounts changing the program's files when it is installed outside your user profile on a drive that
  lets everyone write; the installer restricts permissions on new installs, older ones keep theirs.
- DNS rebinding: a public image address that resolves to a private one can still be fetched (only ports 80 and 443).
- Models are verified when they are downloaded, not each time they are loaded.
