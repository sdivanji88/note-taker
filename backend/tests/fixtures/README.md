# Fixtures

The Kindle notebook text is a synthetic parser example. The Electron smoke tests
generate highlighted text images. Neither requires personal reading data.

Real book photos may contain protected text, handwriting and GPS metadata.
Keep them local and strip metadata before testing. The optional Ollama tests
(`uv run pytest -m live` in `backend/`) skip missing photos.

- `local/sample-p163.jpg` is the original page 163 regression case from *Permutation City*.
- `PXL_*.jpg` files in this directory are optional inputs for the multi-photo report.

Use a local Ollama server and model for private inputs.
