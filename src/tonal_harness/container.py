"""Container runner helpers (TH-FEAT-2.1).

Stages that run in a container must name an image pinned by digest, for
example ``python:3.12-slim@sha256:<64 hex chars>``. Tags alone can change
under the same name, which would break reproducibility, so they are rejected.

Commands run through the Docker CLI with ``--pull never`` (no silent network
pulls) and, when the contract sets ``determinism.network: isolated``, with
``--network none``. The project directory is mounted at ``/workspace``.

Only the standard library is used. The Docker CLI must be installed on the host.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from pathlib import Path

DIGEST_IMAGE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/:-]*@sha256:[0-9a-f]{64}$")
WORKSPACE = "/workspace"
DOCKER = "docker"


class ContainerError(ValueError):
    """Raised when a container stage cannot be run safely."""


def validate_pinned_image(image: object) -> str:
    """Return ``image`` if it is pinned by a sha256 digest; raise otherwise."""
    if not isinstance(image, str) or not DIGEST_IMAGE_RE.match(image):
        raise ContainerError(
            f"image {image!r} must be pinned by digest, for example 'name:tag@sha256:<64 hex chars>'"
        )
    return image


def network_mode(isolated: bool) -> str:
    """Return the Docker network mode for the requested isolation."""
    return "none" if isolated else "bridge"


def build_docker_command(
    *,
    image: str,
    argv: Sequence[str],
    workdir: str | Path,
    env: Mapping[str, str],
    isolated: bool,
    docker: str = DOCKER,
) -> list[str]:
    """Return the ``docker run`` argument list that executes ``argv`` in ``image``.

    The command is passed as separate arguments with an explicit entrypoint, so
    no shell is involved. Environment variables are passed with ``-e``.
    """
    if not argv:
        raise ContainerError("a container command needs at least one argument")
    validate_pinned_image(image)
    command = [
        docker,
        "run",
        "--rm",
        "--pull",
        "never",
        "--network",
        network_mode(isolated),
        "-v",
        f"{Path(workdir).resolve()}:{WORKSPACE}",
        "-w",
        WORKSPACE,
    ]
    for key in sorted(env):
        command.extend(["-e", f"{key}={env[key]}"])
    command.extend(["--entrypoint", argv[0], image, *argv[1:]])
    return command
