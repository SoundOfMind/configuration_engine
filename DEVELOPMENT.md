# Development Guide

This guide describes how to set up a development environment, work with the Configuration Engine source code, and run the project's quality checks.

## 1. Requirements

The development environment requires:

- Python 3.14 or later.
- Git.
- PowerShell on Windows or Bash on Linux.

The development dependencies include:

- **pytest** — automated testing.
- **Ruff** — linting and code formatting.
- **Mypy** — static type checking.
- **types-PyYAML** — type information for PyYAML.

## 2. Get the Source Code

Clone the repository:

```text
git clone https://github.com/SoundOfMind/configuration_engine.git
cd configuration_engine
```

All subsequent commands assume the current directory is the repository root.

### Windows Development Setup (PowerShell)

Create the virtual environment using the Python launcher:

```text
py -3.14 -m venv .venv
```

Activate it:

```text
.\.venv\Scripts\Activate.ps1
```

If PowerShell prevents script execution, you can activate the environment for the current session with:

Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1

## 4. Linux Development Setup (Bash)

The Linux installer can create the virtual environment and install the development dependencies.

From the repository root, run:

```text
./install_ce.sh --dev
```

Alternatively, create and activate the environment manually:

```text
python3 -m venv .venv
```

```text
source .venv/bin/activate
```

## 5. Install Development Dependencies

After activating the virtual environment on either platform, install the project in editable mode with its development dependencies:

```text
python -m pip install -e ".[dev]"
```

Editable installation means changes to the source code are available without reinstalling the package.

If you used the Linux installer with `--dev`, this installation step has already been performed.

Verify the active Python interpreter:

```text
python --version
```

Verify that the development tools are available:

```text
python -m pytest --version
```

```text
python -m ruff --version
```

```text
python -m mypy --version
```

## 6. Project Structure

The repository is organized around the application source, tests, configuration, and documentation.

- `src/configuration_engine/` — application source code.
- `tests/` — automated tests.
- `profiles/` — example and working device profiles.
- `experiments/` — experimental code and supporting material.
- `pyproject.toml` — project metadata, dependencies, and tool configuration.
- `README.md` — project overview and user instructions.
- `ARCHITECTURE.md` — architectural design and component responsibilities.
- `PHILOSOPHY.md` — project principles and design philosophy.
- `ROADMAP.md` — planned work and project direction.
- `SECURITY.md` — security reporting and handling information.

## 7. Development Practices

### General Guidelines

- Keep components focused on their defined responsibilities.
- Prefer explicit control flow and clear error handling.
- Use type annotations for functions, methods, and data structures.
- Keep backend-specific behavior within backend adapters.
- Avoid introducing dependencies on a particular backend into the core application.
- Add or update tests when changing behavior.
- Keep documentation consistent with the implementation.

### Resource Management

Resources such as files, network connections, MQTT clients, and other external handles must be managed carefully.

Use context managers or `try`/`finally` blocks where appropriate to ensure resources are released, including when exceptions occur.

### Testing Changes

When modifying existing behavior, run the relevant tests first. After making changes, run the complete test suite to check for regressions.

New functionality should include tests covering normal operation, relevant failure conditions, and important edge cases.

## 8. Quality Checks

Run the following checks from the repository root with the virtual environment activated.

### Ruff — Linting

```text
python -m ruff check .
```

### Ruff — Formatting

Check formatting without modifying files:

```text
python -m ruff format --check .
```

Apply formatting when needed:

```text
python -m ruff format .
```

### Mypy — Static Type Checking

Run the project's type checker with the native parser disabled:

```text
python -m mypy --no-native-parser src
```

The `--no-native-parser` option is intentional. Use this command rather than the shorter Mypy invocation.

### Pytest — Automated Tests

Run the complete test suite:

```text
python -m pytest
```

Run a specific test file when working on a focused change:

```text
python -m pytest tests/test_configuration_engine.py
```

## 9. Git Workflow

Configuration Engine development uses feature branches and GitHub pull requests.

Before beginning work, check the current branch and working tree:

```text
git status
```

```text
git branch --show-current
```

Create a feature branch for the work:

```text
git switch -c feature/<feature-name>
```

Review changes before staging:

```text
git diff
```

Stage only the files intended for the commit:

```text
git add <files>
```

Review the staged changes:

```text
git diff --cached
```

Commit the changes with a concise description:

```text
git commit -m "Describe the change"
```

Before pushing, update the feature branch with the latest `main`:

```text
git fetch origin
```

```text
git merge origin/main
```

Resolve any conflicts and verify the resulting working tree before pushing.

Push the feature branch:

```text
git push -u origin <branch-name>
```

Create a pull request on GitHub with `main` as the base branch. Review and merge the pull request after the required checks pass.

After merging, update the local `main` branch and delete the local feature branch. If GitHub has not already deleted the remote branch, you can delete it manually.

```text
git switch main
git pull origin main
git branch -d <feature-name>
git push origin --delete <feature-name>
```

Do not commit virtual environments, generated caches, local credentials, or other machine-specific files.

## 10. Documentation

Keep documentation updated as the application changes.

Before completing a feature or significant refactoring, review whether the change affects:

- `README.md` — user-facing instructions and project overview.
- `ARCHITECTURE.md` — component responsibilities or system design.
- `DEVELOPMENT.md` — development setup or workflow.
- `PHILOSOPHY.md` — project principles.
- `ROADMAP.md` — planned work and project direction.
- `SECURITY.md` — security-related guidance.

Documentation should describe the current implementation rather than an earlier design.
