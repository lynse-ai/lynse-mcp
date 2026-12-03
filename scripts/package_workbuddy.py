"""Build the small remote OAuth connector ZIP accepted by WorkBuddy."""
import argparse
import json
from pathlib import Path
import re
from urllib.parse import urlsplit
import zipfile

ROOT = Path(__file__).resolve().parents[1]
FILES = ("connector-meta.json", "mcp.json", "icon.png")
MAX_BYTES = 20_000_000


def _mcp_oauth(metadata: dict) -> dict:
    """Return the server-side OAuth block, rejecting credentials or unknown fields."""
    server_auth = metadata.get("server_auth")
    if metadata.get("auth_mode") != "server-side" or not isinstance(server_auth, dict):
        raise ValueError("connector-meta.json must declare auth_mode=server-side and server_auth")
    if server_auth.get("auth_type") != "mcp_oauth" or set(server_auth) - {"auth_type", "data"}:
        raise ValueError("connector-meta.json server_auth must use auth_type=mcp_oauth")
    data = server_auth.get("data")
    if not isinstance(data, dict) or set(data) != {"mcp_oauth"}:
        raise ValueError("connector-meta.json server_auth.data must contain only mcp_oauth")
    block = data["mcp_oauth"]
    if not isinstance(block, dict) or set(block) - {"server_url", "scopes"}:
        raise ValueError("connector-meta.json server_auth.data.mcp_oauth has unsupported fields")
    scopes = block.get("scopes")
    if scopes is not None and (not isinstance(scopes, str) or not scopes.strip()):
        raise ValueError("connector-meta.json server_auth.data.mcp_oauth.scopes must be a space-separated string")
    return block


def build_package(source: Path, output: Path, *, url: str | None = None) -> dict:
    metadata = json.loads((source / FILES[0]).read_text(encoding="utf-8"))
    config = json.loads((source / FILES[1]).read_text(encoding="utf-8"))
    if metadata.get("type") != "mcp" or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", metadata.get("source", "")):
        raise ValueError("Invalid WorkBuddy connector type or source")
    for field in ("name", "name_en", "description", "description_zh", "description_en", "version", "minWorkbuddyVersion"):
        if not isinstance(metadata.get(field), str) or not metadata[field]:
            raise ValueError(f"Missing connector metadata: {field}")
    for field in ("examples_zh", "examples_en"):
        if not isinstance(metadata.get(field), list) or not metadata[field]:
            raise ValueError(f"Missing connector examples: {field}")
    servers = config.get("mcpServers", {})
    if len(servers) != 1:
        raise ValueError("WorkBuddy requires exactly one MCP server")
    server = next(iter(servers.values()))
    mcp_oauth = _mcp_oauth(metadata)
    if url is not None:
        server["url"] = mcp_oauth["server_url"] = url
    if server.get("type") != "streamableHttp" or set(server) - {"type", "url", "timeout"}:
        raise ValueError("This package uses remote OAuth without embedded credentials or runtime")
    endpoint = urlsplit(server.get("url", ""))
    if endpoint.scheme != "https" or not endpoint.hostname or endpoint.username or endpoint.password or endpoint.query or endpoint.fragment:
        raise ValueError("The remote endpoint must be an HTTPS URL without credentials, query or fragment")
    auth_endpoint = urlsplit(str(mcp_oauth.get("server_url", "")))
    if auth_endpoint.scheme != "https" or not auth_endpoint.hostname or auth_endpoint.username or auth_endpoint.password or auth_endpoint.query or auth_endpoint.fragment:
        raise ValueError("server_auth.data.mcp_oauth.server_url must be an HTTPS URL without credentials, query or fragment")
    if mcp_oauth["server_url"] != server["url"]:
        raise ValueError("server_auth.data.mcp_oauth.server_url must match the MCP endpoint")
    payloads = {
        FILES[0]: (json.dumps(metadata, ensure_ascii=False, indent=2) + "\n").encode(),
        FILES[1]: (json.dumps(config, ensure_ascii=False, indent=2) + "\n").encode(),
        FILES[2]: (source / FILES[2]).read_bytes(),
    }
    unpacked = sum(len(data) for data in payloads.values())
    if unpacked >= MAX_BYTES:
        raise ValueError("Unpacked connector must be below 20 MB")
    output.parent.mkdir(parents=True, exist_ok=True)
    # Explicit members prevent local secrets, caches and runtimes entering the ZIP.
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name, data in payloads.items():
            info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, data)
    size = output.stat().st_size
    if size >= MAX_BYTES:
        output.unlink()
        raise ValueError("Connector ZIP must be below 20 MB")
    return {"path": str(output), "bytes": size, "unpacked_bytes": unpacked, "files": list(FILES), "url": server["url"]}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", help="Override the default test URL with the deployed production HTTPS endpoint")
    parser.add_argument("--output", type=Path, default=ROOT / "dist" / "lynse-workbuddy.zip")
    args = parser.parse_args()
    try:
        result = build_package(ROOT / "integrations" / "workbuddy", args.output.resolve(), url=args.url)
    except (ValueError, OSError) as error:
        parser.exit(1, f"Cannot package WorkBuddy connector: {error}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
