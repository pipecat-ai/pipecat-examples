"""List the examples that deploy to Pipecat Cloud.

An example deploys when its directory holds a ``pcc-deploy.toml`` next to a
``Dockerfile``. This script finds those directories, reads each config and
prints a GitHub Actions matrix for the "Deploy to Pipecat Cloud" workflow,
which passes each entry to ``daily-co/pipecat-cloud-deploy-action``.

Usage:
    python scripts/pcc_deploy_targets.py                      # every example
    python scripts/pcc_deploy_targets.py --changed-files a,b  # only these
    python scripts/pcc_deploy_targets.py --only simple-chatbot/server

It exits non-zero if two examples use the same ``agent_name``, or if a
config is missing a field the action needs, so the workflow can also run it
on pull requests as a check.
"""

import argparse
import json
import os
import sys
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CONFIG_NAME = "pcc-deploy.toml"

# Directories that hold a pcc-deploy.toml but are not deployable examples.
# Keep a reason next to each entry.
EXCLUDED_PATHS: dict[str, str] = {}


def find_configs(root: Path) -> list[Path]:
    """Return every pcc-deploy.toml outside hidden and dependency folders."""
    configs = []
    for path in root.rglob(CONFIG_NAME):
        rel_parts = path.relative_to(root).parts
        if any(p.startswith(".") or p in ("node_modules", "__pycache__") for p in rel_parts):
            continue
        configs.append(path)
    return sorted(configs)


def build_target(config_path: Path, root: Path) -> dict:
    """Turn one pcc-deploy.toml into the inputs the deploy action takes."""
    example_dir = config_path.parent
    rel_dir = example_dir.relative_to(root).as_posix()
    with config_path.open("rb") as f:
        config = tomllib.load(f)

    errors = []
    agent_name = config.get("agent_name")
    if not agent_name:
        errors.append("agent_name is missing")
    if not (example_dir / "Dockerfile").is_file():
        errors.append("no Dockerfile next to pcc-deploy.toml")

    scaling = config.get("scaling", {})
    krisp_viva = config.get("krisp_viva", {})

    target = {
        "name": rel_dir.replace("/", "-"),
        "path": rel_dir,
        "agentName": agent_name or "",
        "secretSet": config.get("secret_set", ""),
        "agentProfile": config.get("agent_profile", ""),
        "region": config.get("region", ""),
        "krispViva": krisp_viva.get("audio_filter", ""),
        "minAgents": str(scaling.get("min_agents", "")),
        "maxAgents": str(scaling.get("max_agents", "")),
        "errors": errors,
    }

    # Settings the action has no input for yet. They are reported so they
    # are not silently dropped.
    unsupported = [key for key in ("enable_krisp", "websocket_auth", "image") if key in config]
    target["unsupported"] = unsupported
    return target


def is_changed(target_path: str, changed_files: list[str]) -> bool:
    prefix = target_path + "/"
    return any(f.startswith(prefix) for f in changed_files)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--changed-files",
        help="Comma- or newline-separated repo-relative paths. Only examples "
        "with a changed file are listed.",
    )
    parser.add_argument(
        "--only",
        help="Comma-separated example paths (or 'all'). Only these are listed.",
    )
    parser.add_argument("--root", default=str(REPO_ROOT), help=argparse.SUPPRESS)
    args = parser.parse_args()

    root = Path(args.root).resolve()
    targets = []
    for config_path in find_configs(root):
        rel_dir = config_path.parent.relative_to(root).as_posix()
        if rel_dir in EXCLUDED_PATHS:
            continue
        targets.append(build_target(config_path, root))

    failed = False
    for target in targets:
        for error in target.pop("errors"):
            print(f"::error file={target['path']}/{CONFIG_NAME}::{error}", file=sys.stderr)
            failed = True
        unsupported = target.pop("unsupported")
        if unsupported:
            print(
                f"::warning file={target['path']}/{CONFIG_NAME}::"
                f"Not passed to the deploy action (no matching input): {', '.join(unsupported)}",
                file=sys.stderr,
            )

    by_name: dict[str, list[str]] = {}
    for target in targets:
        if target["agentName"]:
            by_name.setdefault(target["agentName"], []).append(target["path"])
    for agent_name, paths in by_name.items():
        if len(paths) > 1:
            print(
                f"::error::agent_name '{agent_name}' is used by more than one example: "
                f"{', '.join(paths)}. Each example needs its own agent_name.",
                file=sys.stderr,
            )
            failed = True

    if failed:
        return 1

    if args.only and args.only.strip().lower() != "all":
        wanted = {p.strip().strip("/") for p in args.only.split(",") if p.strip()}
        unknown = wanted - {t["path"] for t in targets}
        if unknown:
            print(
                f"::error::Not a deployable example: {', '.join(sorted(unknown))}", file=sys.stderr
            )
            return 1
        targets = [t for t in targets if t["path"] in wanted]
    elif args.changed_files is not None:
        changed = [f.strip() for f in args.changed_files.replace("\n", ",").split(",") if f.strip()]
        targets = [t for t in targets if is_changed(t["path"], changed)]

    matrix = {"include": targets}
    print(json.dumps(matrix, indent=2), file=sys.stderr)
    output = os.environ.get("GITHUB_OUTPUT")
    if output:
        with open(output, "a") as f:
            f.write(f"matrix={json.dumps(matrix)}\n")
            f.write(f"count={len(targets)}\n")
    else:
        print(json.dumps(matrix))
    return 0


if __name__ == "__main__":
    sys.exit(main())
