# Internal Release Workflow

This repo uses an internal artifact release workflow. It packages the signed-off code and the accepted runtime evidence into a reusable handoff bundle under `releases/<version>/`.

## Prerequisites

- `pyproject.toml` has the intended release version
- `CHANGELOG.md` contains the matching release entry
- distributable artifacts can be built locally
- an accepted live-acceptance bundle already exists, for example:
  - `logs/live_acceptance_20260329T113006Z`

## Supported Commands

Validate release inputs:

```bash
make release-validate
```

Create only the internal release bundle:

```bash
ACCEPTANCE_BUNDLE=logs/live_acceptance_20260329T113006Z \
make release-bundle
```

Run the full workflow in one step:

```bash
ACCEPTANCE_BUNDLE=logs/live_acceptance_20260329T113006Z \
make release-internal
```

Verify an assembled release bundle before handoff:

```bash
RELEASE_DIR=releases/0.1.4 \
make verify-release
```

## Output Layout

Successful runs create:

- `releases/<version>/release_manifest.json`
- `releases/<version>/dist/`
- `releases/<version>/acceptance/`
- `releases/<version>/CHANGELOG.md`
- `releases/<version>/RELEASE_HANDOFF_RUNTIME_SIGNOFF.md`

The acceptance directory is a full copy of the provided live-acceptance bundle so the release keeps the entire evidence set, not just a summary.

## Validation Rules

The workflow fails closed when:

- `ACCEPTANCE_BUNDLE` is missing
- the acceptance bundle path does not exist
- `acceptance_summary.json` does not report `status = passed`
- `acceptance_summary.json` contains warnings
- required acceptance files are missing
- for `0.1.3+`, required UI smoke files or `ui_summary` are missing
- the wheel or sdist in `dist/` does not match the version in `pyproject.toml`
- `releases/<version>/` already exists

The release verifier fails closed when:

- `RELEASE_DIR` is missing
- `release_manifest.json` is missing
- copied acceptance files are incomplete
- copied acceptance status is not fully passed
- for `0.1.3+`, copied UI smoke files or `ui_summary` are missing
- manifest smoke runtime does not match the copied smoke summary
- the bundled wheel cannot be installed cleanly with the expected version and console entrypoints

## No Partial Success

Internal release handoff is all-or-nothing.

- Do not reuse partial output from a failed release run.
- If `releases/<version>/` already exists, delete it manually only if you intentionally want to rebuild that release bundle.
- Prefer bumping the version for a new release instead of overwriting an existing directory.
