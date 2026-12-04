"""Start and stop the Docker stack (twin + OpenPLC) from Python, for tests and runs."""

import os
import shutil
import subprocess
import time
from pathlib import Path

from plc.link import PlantLink

PROJECT_DIR = Path(__file__).resolve().parent.parent
DOCKER_FALLBACK = r"C:\Program Files\Docker\Docker\resources\bin\docker.exe"
STOPPED = 2


def docker_command():
    """Path of the docker program, or None if Docker is not installed."""
    found = shutil.which("docker")
    if found:
        return found
    if os.path.exists(DOCKER_FALLBACK):
        return DOCKER_FALLBACK
    return None


def compose(*args, speed_factor=1, plc_speed_factor=1, extra_env=None):
    """Run 'docker compose ...' in the project folder.

    speed_factor: the twin's simulated seconds per real second.
    plc_speed_factor: the same for the PLC (1 = real time). Give both the same
        value to run the whole machine faster with the PLC's timing intact.
    extra_env: more environment values for docker-compose.yml (they win over .env).
    """
    env = dict(os.environ, TWIN_SPEED_FACTOR=str(speed_factor), PLC_SPEED_FACTOR=str(plc_speed_factor),
               **(extra_env or {}))
    # Docker prints UTF-8 progress characters; the Windows default codec cannot read them.
    return subprocess.run([docker_command(), "compose", *args], cwd=PROJECT_DIR, env=env,
                          capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=600)


def wait_until_ready(timeout_s=60):
    """Wait until the PLC is STOPPED with a healthy link to the twin.

    Output: a connected PlantLink, or None on timeout.
    """
    link = PlantLink()
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            if link.connect():
                status = link.plc_status()
                if status["state"] == STOPPED and status["interlock_bits"] == 0:
                    return link
        except Exception:
            pass
        time.sleep(1)
    link.close()
    return None
