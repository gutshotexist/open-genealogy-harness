# Kraken HTR model

`scripts/setup_kraken.sh` installs an isolated CPU-only Kraken environment and
downloads the recognition model used by the `handwriting` preset.

- Model: Pretrained multilingual Party base model
- Record: <https://zenodo.org/records/20642057>
- DOI: `10.5281/zenodo.20642057`
- File: `party-multilingual-20642057/model.safetensors`
- Size: `518329816` bytes
- MD5: `cf165e67061d492b72f600a6a72b7c61`
- License: Apache-2.0
- Kraken: 7.0.2
- Party plugin commit: `c2589b1b515ed690f883c6afaef6c01ce29bf72d`

The model includes Cyrillic, Russian and Ukrainian material, but it is a
multilingual base model intended for further fine-tuning. Its output is a
search and transcription aid, not documentary proof. Keep corrections paired
with the source image so a project-specific model can be trained later.

The project does not call `.venv-kraken/bin/kraken` directly. Virtual
environment entry points contain absolute shebangs and break when the project
directory is moved. Use the relocation-safe launcher:

```bash
scripts/kraken_wrapper.sh --version
```

For the current handwritten Cyrillic workflow Kraken is the baseline
segmenter. Recognition is performed by the NAF TrOCR model described in
`models/htr/README.md`.
