"""Write a folder that builds into an OpenEnv container with a pool of environments inside.

The container is the sandbox here, so package code runs as a plain process in it, as an
unprivileged user. Only put packages in it that a validator has accepted.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from gymforge.ep.loader import canonical_tar
from gymforge.ep.spec import Package

ROOT = Path(__file__).resolve().parents[1]
OPENENV = "openenv-core==0.3.0"

YAML = """spec_version: 1
name: gymforge
type: space
runtime: fastapi
app: server.app:app
port: 8000
"""

APP = '''"""OpenEnv entry point; see gymforge/export/openenv_server.py."""

from gymforge.export.openenv_server import app


def main(host: str = "0.0.0.0", port: int = 8000) -> None:
    import uvicorn

    uvicorn.run(app, host=host, port=port)


if __name__ == "__main__":
    main()
'''


def _pins() -> tuple[str, str]:
    """Base image and libraries of the validators' sandbox: rewards must come out the same."""
    text = (ROOT / "sandbox" / "Dockerfile").read_text(encoding="utf-8")
    base = next(line.split()[1] for line in text.splitlines() if line.startswith("FROM "))
    libraries = [word for word in text.split() if "==" in word]
    return base, " ".join(libraries)


def _dockerfile() -> str:
    base, libraries = _pins()
    return f"""FROM {base}

RUN pip install --no-cache-dir {libraries} pyyaml {OPENENV}

WORKDIR /app/env
COPY . /app/env

ENV PYTHONPATH=/app/env PYTHONHASHSEED=0 PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 HOME=/tmp \\
    GF_RUNNER=process GF_PACKAGES=/app/env/packages
USER 65534:65534
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \\
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)"
CMD ["uvicorn", "server.app:app", "--host", "0.0.0.0", "--port", "8000"]
"""


def _pyproject() -> str:
    return f"""[build-system]
requires = ["setuptools>=68"]
build-backend = "setuptools.build_meta"

[project]
name = "openenv-gymforge"
version = "0.1.0"
description = "Verifiable reasoning environments from the Gymforge subnet"
requires-python = ">=3.12"
dependencies = ["{OPENENV}", "pyyaml>=6", {", ".join(f'"{p}"' for p in _pins()[1].split())}]

[project.scripts]
server = "server.app:main"

[tool.setuptools]
packages = ["server", "gymforge", "gymforge.ep", "gymforge.export", "gymforge.sandbox"]
"""


def _readme(packages: list[Package]) -> str:
    rows = "\n".join(
        f"| {p.manifest.name} | {p.manifest.levels} | {', '.join(p.manifest.skill_tags)} |" for p in packages
    )
    return f"""---
title: Gymforge
sdk: docker
app_port: 8000
tags: [openenv]
---

# Gymforge environments for OpenEnv

{len(packages)} verifiable reasoning environments, built by miners of the Gymforge subnet on Bittensor.

    docker build -t gymforge-openenv . && docker run --rm -p 8000:8000 gymforge-openenv

```python
from gymforge.export.openenv_server import GymforgeAction, GymforgeEnv

with GymforgeEnv(base_url="http://localhost:8000").sync() as env:
    task = env.reset(env="{packages[0].manifest.name}", level=2, seed=7).observation
    result = env.step(GymforgeAction(response="Answer: ..."))
    print(result.reward)
```

`reset` takes `env`, `level` (0 is the easiest) and `seed`; what is left out is drawn at random.
Every episode has one step, and the reward is between 0 and 1.

| environment | levels | skills |
|---|---|---|
{rows}
"""


def write_image(packages: list[Package], out: Path) -> None:
    if not packages:
        raise ValueError("no packages to export")
    if out.exists() and any(out.iterdir()):
        raise ValueError(f"{out} is not empty")
    packages = sorted(packages, key=lambda p: p.manifest.name)
    names = [p.manifest.name for p in packages]
    if len(set(names)) != len(names):
        raise ValueError("two packages have the same name")
    (out / "packages").mkdir(parents=True)
    (out / "server").mkdir()
    for package in packages:
        (out / "packages" / f"{package.manifest.name}.tar").write_bytes(canonical_tar(package))
    for part in ("ep", "sandbox"):
        shutil.copytree(ROOT / part, out / "gymforge" / part, ignore=shutil.ignore_patterns("__pycache__"))
    (out / "gymforge" / "export").mkdir()
    for name in ("__init__.py", "export/__init__.py", "export/episode.py", "export/openenv_server.py"):
        shutil.copyfile(ROOT / name, out / "gymforge" / name)
    files = {
        "openenv.yaml": YAML, "server/app.py": APP, "server/__init__.py": "", "server/Dockerfile": _dockerfile(),
        "Dockerfile": _dockerfile(), "pyproject.toml": _pyproject(), "README.md": _readme(packages),
    }
    for name, text in files.items():
        (out / name).write_text(text, encoding="utf-8", newline="\n")
