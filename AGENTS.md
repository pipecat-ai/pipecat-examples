# AGENTS.md: Working in pipecat-examples

Guidance for AI coding agents (Claude Code, Codex and others) that add or change examples in this repo.

## Adding, moving or removing an example

Every example with its own `pyproject.toml` must have an entry in [`scripts/demos.json`](scripts/demos.json). The **Test Demos** workflow (`.github/workflows/test-demos.yaml`) builds its smoke-test matrix from that file, so an example without an entry is never tested in CI.

When you add, rename, move or delete an example, update `scripts/demos.json` in the same PR.

### Entry format

```json
{
  "path": "open-telemetry/langfuse",
  "runCommand": "uv run bot.py",
  "skip": false
}
```

- `path`: the directory that holds the example's `pyproject.toml`, relative to the repo root. The smoke test runs `uv sync` and then `runCommand` from there.
- `runCommand`: the command the example's README tells users to run. Add the transport flag if the bot needs one to start (for example, `uv run bot.py -t daily`).
- `skip`: set to `true` when the example can't start in CI, and give a `skipReason`. Typical reasons are a cloud deployment (AgentCore, Modal, Fly.io, SageMaker), local hardware such as an audio device, or a separate service that must already be running.
- Keep the list sorted by `path`.
- If one project has several bots, add one entry per bot with the same `path` and different `runCommand`s (see `runner-examples` and `sip`). CI gives each its own job.

### Verify the entry before opening a PR

The smoke test passes if the command runs for 30 seconds without crashing, or exits cleanly. Run it locally the way CI does:

```bash
UV_PYTHON=3.12 \
  OPENAI_API_KEY=mock DEEPGRAM_API_KEY=mock CARTESIA_API_KEY=mock \
  python scripts/smoke_test_demo.py <path> --command "<runCommand>" --timeout 30
```

- Use mock keys only, as CI does. The full list is in the `env:` block of `test-demos.yaml`. Don't rely on a local `.env` with real keys: CI has none, so a demo that passes only with real keys will fail there.
- If the example needs a new environment variable just to start, add a mock value to the `env:` block in `test-demos.yaml`. Don't mark the example `skip` for that.
- Use Python 3.12, the version CI installs. Newer local Pythons may lack wheels for some dependencies.
- Run one demo at a time. Most bind port 7860.

On a pull request, CI only smoke-tests demos whose own folder changed. A PR that only edits `scripts/demos.json` tests none of its entries, so run them locally or trigger the workflow by hand on your branch:

```bash
gh workflow run test-demos.yaml --ref <branch>
```

### Pipecat Cloud deploys

An example whose folder has a `pcc-deploy.toml` next to a `Dockerfile` is deployed to Pipecat Cloud by the **Deploy to Pipecat Cloud** workflow (`.github/workflows/deploy-pipecat-cloud.yaml`) whenever its folder changes on `main`. It uses the official [`daily-co/pipecat-cloud-deploy-action`](https://github.com/daily-co/pipecat-cloud-deploy-action).

- `agent_name` must be unique across the repo. Check with `python scripts/pcc_deploy_targets.py`, which also runs on pull requests that touch a `pcc-deploy.toml` or `Dockerfile`.
- Each deployed example's README starts with a "View on Pipecat Cloud" button. Add or refresh it with `python scripts/pcc_deploy_targets.py --update-readmes`; pull requests fail if it's missing.
- If the example needs a new secret set, say so in the PR so a maintainer can create it in the examples' Pipecat Cloud organization.

### Also update the README

Add new examples to the matching category in the root [`README.md`](README.md).

## Building a Pipecat app

For scaffolding, finding current Pipecat APIs and running evals, see [`phonellm/AGENTS.md`](phonellm/AGENTS.md).
