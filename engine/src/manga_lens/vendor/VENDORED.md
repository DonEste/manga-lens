# Vendored third-party code

## hayai (`hayai/`)

| | |
|---|---|
| What | Model code of the Hayai OCR v2.7 "supernova" (configuration, modeling and processing modules) |
| Source | https://huggingface.co/JustANormalTinkerer/hayai-ocr-v2.7-supernova |
| Revision | `b00317ed69fccee5f787187d913fcf8a96f37f65` |
| Licence | Apache-2.0, as declared in the upstream model card (`hayai/README.md`). The upstream repository ships no separate LICENSE file, so no licence text is included here; see the Apache-2.0 text at https://www.apache.org/licenses/LICENSE-2.0 |
| Changes | None. The files are byte-identical to the pinned revision |

The code is loaded by `manga_lens.readers.hayai` as a synthetic package, so `trust_remote_code` is never used and nothing
is fetched at run time. The weights are not vendored; they are downloaded by `manga-lens setup` (see `models.toml`).

`hayai/.gitattributes` is the upstream file (Hugging Face LFS rules). It matches none of the vendored files.

### Integrity

`engine/tests/test_vendor.py` checks these SHA-256 digests. If you update the vendored code, change the revision above, replace
the files with the new upstream ones **unmodified**, and update this table.

| File | SHA-256 |
|---|---|
| `.gitattributes` | `11ad7efa24975ee4b0c3c3a38ed18737f0658a5f75a0a96787b576a78a023361` |
| `README.md` | `5bb13b57803a37b927dc136bd08858d12efe85bfb76ab8ae650b72e8ea0238f2` |
| `config.json` | `e5cf0e59b888ef29155edb40b28f42184b1e22523fca3b38ba62261e743cb91b` |
| `configuration_hayai.py` | `bbff66c6a1bb7ee2f8097359992546e1c440b65285c608c22c41b204d13927fe` |
| `modeling_hayai.py` | `106da8660e78aec0b6174d71e9045a2ad0022691e8a5bd0b2e9cb157b50d987a` |
| `preprocessor_config.json` | `bd64b7f81adb30a4d6ab4a24cda78ddad3eced0c1dfa6c58d87ed10dd069de95` |
| `processing_hayai.py` | `b7ab25241456e6d3e20d74dedb33c22ef7aeb9c841d378c3f8da096029fc0142` |
| `processor_config.json` | `0da16f576f41bc6ab34f456d2cc2a9ef89b9076d68b9e86b612bfb94da5478cb` |
| `tokenizer_config.json` | `6fb6c69afaedf1275872d3e62e276fd4467bd00da7a84cbbb5566a2cd28f58f6` |
