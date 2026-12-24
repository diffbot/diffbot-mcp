"""Client manifests agree with the server about the token variable. No network."""

import json
import pathlib

from diffbot_mcp.api import CREDENTIALS_KEY

ROOT = pathlib.Path(__file__).resolve().parent.parent


def test_gemini_extension_sets_the_standard_token_variable():
    manifest = json.loads((ROOT / "gemini-extension.json").read_text(encoding="utf-8"))
    assert [setting["envVar"] for setting in manifest["settings"]] == [CREDENTIALS_KEY]
