# Automated Tests

For the PDLC fork, use [Forge](https://github.com/FerrPOINT/services-base/blob/main/docs/CI_CONVENTION.md) for checks on the exact GitHub source commit. The same test commands can be run locally in an isolated environment.

Install the project's test extra and WeasyPrint system libraries. Warm the `o200k_base` and `cl100k_base` tiktoken caches before blocking network access. Run the package and ASGI import checks and the offline suite with Python 3.12, 3.13 and 3.14.

```bash
python -m pip install -e ".[test]"
python -c 'import tiktoken; [tiktoken.get_encoding(name) for name in ("o200k_base", "cl100k_base")]'
python -c 'from gpt_researcher import GPTResearcher; from backend.server.app import app'
GPTR_BLOCK_NETWORK=1 python -m pytest tests/ --collect-only -q
GPTR_BLOCK_NETWORK=1 python -m pytest tests/ --timeout=60 \
  --deselect tests/test_researcher_logging.py \
  --deselect tests/test_logging_output.py \
  --deselect tests/test_mcp.py
node --test tests/frontend/*.cjs tests/frontend/*.mjs
```

When plugin manifests or skills change, include the Codex plugin quality gate, with a minimum score of 80 and failure on high-severity findings. Include the cost-analysis checks for changes to model pricing or usage accounting.

Run the deselected provider-backed tests separately in Forge with an authorized provider configuration. Use the existing Compose test profile where applicable:

```bash
docker compose --profile test run --rm gpt-researcher-tests
```
