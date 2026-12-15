import re
import subprocess
from pathlib import Path

import pytest

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]

pytestmark = pytest.mark.feature("katello")


def _deployed_repository_names(server):
    """Derive the published repository names from the deployed image units."""
    result = server.run(
        "find /etc/containers/systemd -maxdepth 1 -type f -name '*.image' -print"
    )

    assert not result.failed

    paths = result.stdout.splitlines()
    assert paths, "No deployed .image units found"

    names = []
    for path in paths:
        content = server.file(path).content_string
        match = re.search(r"^Image=(.+)$", content, re.MULTILINE)
        assert match, f"No Image= entry in {path}"

        ref = match.group(1).split("@", 1)[0]
        last = ref.rsplit("/", 1)[-1]
        if ":" in last:
            ref = ref.rsplit(":", 1)[0]
        names.append(ref.rsplit("/", 1)[-1])

    return sorted(names)


def test_setup_infra_images_publishes_deployed_images(server):
    expected = _deployed_repository_names(server)

    def run_setup():
        return subprocess.run(
            [
                str(REPOSITORY_ROOT / "foremanctl"),
                "setup-infra-images",
                "-e",
                "images_air_gapped=true",
            ],
            cwd=REPOSITORY_ROOT,
            capture_output=True,
            text=True,
        )

    result = run_setup()
    output = f"{result.stdout}\n{result.stderr}"
    assert result.returncode == 0, output

    for name in expected:
        assert f"/{name}" in output, f"{name} missing from output:\n{output}"

    # A second run must be idempotent.
    result = run_setup()
    assert result.returncode == 0, f"{result.stdout}\n{result.stderr}"
