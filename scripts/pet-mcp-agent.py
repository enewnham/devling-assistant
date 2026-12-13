import argparse
import os
import plistlib
from pathlib import Path

from scripts.launch_agent import launchctl, unload, unload_for_install

LABEL = "dev.devling.mcp"
ROOT = Path(__file__).resolve().parents[1]


def install(
    domain: str,
    service: str,
    plist: Path,
    port: int = 18765,
    write_token_file: Path | None = None,
    allowed_hosts: tuple[str, ...] = (),
) -> None:
    for relative in ("pet.config.json", ".venv/bin/python"):
        path = ROOT / relative
        if not path.is_file():
            raise SystemExit(
                f"Missing {path}. Run make setup and configure the pet first."
            )
    logs = Path.home() / "Library/Logs/Devling"
    logs.mkdir(parents=True, exist_ok=True)
    plist.parent.mkdir(parents=True, exist_ok=True)
    arguments = [
        str(ROOT / ".venv/bin/python"),
        "-m",
        "pet_daemon.mcp",
        "--http",
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
    ]
    if write_token_file is not None:
        arguments.extend(
            ("--write-token-file", str(write_token_file.expanduser().absolute()))
        )
    for allowed_host in allowed_hosts:
        arguments.extend(("--allowed-host", allowed_host))
    payload = plistlib.dumps(
        {
            "Label": LABEL,
            "ProgramArguments": arguments,
            "WorkingDirectory": str(ROOT),
            "RunAtLoad": True,
            "KeepAlive": {"SuccessfulExit": False},
            "LimitLoadToSessionType": "Aqua",
            "ThrottleInterval": 10,
            "Umask": 0o077,
            "StandardOutPath": str(logs / "mcp-stdout.log"),
            "StandardErrorPath": str(logs / "mcp-stderr.log"),
        }
    )
    unload_for_install(service)
    plist.write_bytes(payload)
    launchctl("enable", service)
    launchctl("bootstrap", domain, str(plist))
    print(f"Installed {plist}")
    print(f"Startup logs: {logs}")


def port_number(value: str) -> int:
    port = int(value)
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError("Port must be between 1 and 65535")
    return port


def main() -> None:
    parser = argparse.ArgumentParser(description="Manage the Devling MCP LaunchAgent")
    parser.add_argument("action", choices=("install", "uninstall", "restart", "status"))
    parser.add_argument("--port", type=port_number, default=18765)
    parser.add_argument("--write-token-file", type=Path)
    parser.add_argument("--allowed-host", action="append", default=[])
    args = parser.parse_args()
    domain = f"gui/{os.getuid()}"
    service = f"{domain}/{LABEL}"
    plist = Path.home() / "Library/LaunchAgents" / f"{LABEL}.plist"

    match args.action:
        case "install":
            install(
                domain,
                service,
                plist,
                args.port,
                args.write_token_file,
                tuple(args.allowed_host),
            )
        case "uninstall":
            unload(service)
            plist.unlink(missing_ok=True)
            print(f"Uninstalled {plist}")
        case "restart":
            launchctl("kickstart", "-k", service)
        case "status":
            launchctl("print", service)


if __name__ == "__main__":
    main()
