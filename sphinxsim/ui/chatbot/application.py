"""Launch the standalone Chainlit chatbot server."""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from sphinxsim.ui.theme import get_theme_name, normalize_theme


def build_chainlit_config(
    *,
    theme: str | None = None,
    language: str | None = None,
) -> str:
    """Build the Chainlit ``config.toml`` text with an explicit UI theme."""
    resolved_theme = normalize_theme(theme)
    language_line = f'language = "{language}"\n' if language else ""
    return f"""[meta]
generated_by = "2.11.1"

[UI]
name = "SPHinXsim"
description = "General-purpose SPHinXsim chatbot"
default_theme = "{resolved_theme}"
{language_line}layout = "wide"
cot = "hidden"

[features.spontaneous_file_upload]
enabled = true
accept = ["application/pdf", "image/png", "image/jpeg", "image/gif", "image/webp"]
max_files = 10
max_size_mb = 20
"""


_CHAINLIT_CONFIG = build_chainlit_config()


class ChatbotDependencyError(RuntimeError):
    """Raised when the optional Chainlit dependency is unavailable."""


def _chainlit_command(
    *,
    host: str,
    port: int,
    headless: bool,
    watch: bool,
) -> list[str]:
    """Build the child-process command without importing Chainlit internals."""
    target = Path(__file__).with_name("chainlit_app.py").resolve()
    command = [
        sys.executable,
        "-m",
        "chainlit",
        "run",
        str(target),
        "--host",
        host,
        "--port",
        str(port),
    ]
    if headless:
        command.append("--headless")
    if watch:
        command.append("--watch")
    return command


def launch_chatbot(
    *,
    host: str = "127.0.0.1",
    port: int = 8000,
    headless: bool = False,
    watch: bool = False,
    theme: str | None = None,
) -> int:
    """Run Chainlit in an isolated local app root and return its exit code."""
    if importlib.util.find_spec("chainlit") is None:
        raise ChatbotDependencyError(
            "Chainlit is not installed. Install the chatbot extra with: "
            "pip install -e .[chatbot]"
        )
    if not 1 <= port <= 65535:
        raise ValueError("chatbot port must be between 1 and 65535")

    command = _chainlit_command(
        host=host,
        port=port,
        headless=headless,
        watch=watch,
    )
    environment = os.environ.copy()
    # Chainlit inherits the terminal's working directory, but make the Agent
    # project root explicit so the Chatbot and CLI resolve the same case files.
    project_root = Path.cwd().resolve()
    environment.setdefault("SPHINXSIM_AGENT_PROJECT_ROOT", str(project_root))
    environment.setdefault(
        "SPHINXSIM_AGENT_WORKSPACE",
        str(project_root / ".build-temp" / "chatbot_agent"),
    )
    # Chainlit's Click command treats a generic DEBUG variable as the value for
    # its boolean --debug option. Build environments commonly set DEBUG=release,
    # which is not a valid boolean and would prevent the server from starting.
    environment.pop("DEBUG", None)
    with tempfile.TemporaryDirectory(prefix="sphinxsim-chainlit-") as app_root:
        # Chainlit writes generated configuration and temporary files below APP_ROOT.
        # Keeping it outside both the repository and site-packages makes the command
        # work from source trees, build directories, and installed wheels alike.
        environment["CHAINLIT_APP_ROOT"] = app_root
        config_directory = Path(app_root, ".chainlit")
        config_directory.mkdir()
        config_directory.joinpath("config.toml").write_text(
            build_chainlit_config(theme=theme or get_theme_name()),
            encoding="utf-8",
        )
        # The actual greeting is sent by on_chat_start; suppress Chainlit's
        # generic developer welcome page.
        Path(app_root, "chainlit.md").write_text("", encoding="utf-8")
        return subprocess.call(command, env=environment, cwd=str(project_root))
