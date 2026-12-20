# Devling

A macOS desktop companion for your ongoing work.

![Devling demo](docs/media/devling.webp)

## Quick start

Requires macOS 12+, Swift 6.0+, Git, [uv](https://docs.astral.sh/uv/), an Anthropic API key, and a pet sprite pack.

Find pets at [OpenPets packs](https://openpets.dev/packs) or [OpenPet Hatchery](https://github.com/chenmi319/openpet-hatchery). Download a V2 pet ZIP, then run these commands from the repository root:

```sh
make setup
make build
scripts/fetch-assets.sh --zip ~/Downloads/pet.zip --pet my-pet
cp pet.config.example.json pet.config.json
export ANTHROPIC_API_KEY='your-api-key'
bin/pet-daemon
```

### Sign local builds

For a stable overlay identity across rebuilds, run `make setup-signing`. It
creates a self-signed `devling dev` identity in your login Keychain, trusts it
for code signing, and builds the app. Approve the Keychain prompt if asked.
Run the same target to reuse the identity after cleaning the build directory.

`make build` uses the identity saved in `overlay/.build/signing-identity` or
signs ad hoc if none is saved. To select and save another identity, run
`DEVLING_SIGN_IDENTITY="<identity>" make build`.

### Run in the background

The pet can run as a daemon and start automatically at login.
Save your API key in `.env` at the repository root:

```sh
ANTHROPIC_API_KEY='your-api-key'
```

Install:

```sh
make install-agent
```

Use `make restart-agent` after changing configuration and `make uninstall-agent`
to stop the pet and remove it from login startup.

Edit `pet.config.json` to customize the pet's voice and
settings, then restart. If you imported a pack with a different name, set `pet_dir`
to its directory under `assets/pets/`.

Drag the pet to move it. Click it for a remark about your agents’ work and use
the on-screen buttons to see the supporting reports. When work goes quiet, the
pet can keep you company or rest. Tune its mood and idle timing under
`behavior.mood` in `pet.config.json`.

## Connect your agents

Add the client and hook adapter to PATH before launching your coding tool:

```sh
export PATH="$PWD/bin:$PWD/scripts:$PATH"
```

Merge the hooks from the matching example into your coding tool configuration, preserving unrelated settings and handlers:

| Coding tool | Example | Destination |
| --- | --- | --- |
| Claude Code | [claude-settings.json](examples/claude-settings.json) | `~/.claude/settings.json` |
| Codex | [codex-hooks.json](examples/codex-hooks.json) | `~/.codex/hooks.json` |
| Grok Build | [grok-hooks.json](examples/grok-hooks.json) | A new file in `~/.grok/hooks/`, such as `devling.json` |

If the coding tool cannot find `pet-hook` through PATH, replace it in the hook commands with the absolute path to `scripts/pet-hook`. In Codex, review and trust the definitions through `/hooks`. Grok also runs Claude Code's hooks by default, so set `[compat.claude] hooks = false` in `~/.grok/config.toml` to keep Grok sessions from reporting twice.

For commands outside a coding tool, use the wrapper:

```sh
examples/pet-run pytest
```

## Optional integrations

- [Session integration](docs/session-contract.md) connects agent sessions and their work assignments.
- [Session naming](docs/session-naming.md) gives agent sessions short names. Enable [Linear ticket titles](docs/session-naming.md#current-ticket-titles) to name work from its current scope.
- [Desktop notifications](docs/notifications.md#desktop-notifications) show unseen agent replies and pending questions in macOS Notification Center.
- [Command notifications](docs/notifications.md) run a local command on selected agent events.
- [MCP](docs/mcp.md) gives other agents access to captured work.

## Development

Run Make from the repository root. The Python daemon uses [daemon/](daemon/)
and its own virtual environment in `daemon/.venv`. The Swift package in
[overlay/](overlay/) builds the overlay and asset importer in `overlay/.build`.
Set `overlay_binary` in `pet.config.json` to `overlay/.build/Devling.app/Contents/MacOS/Devling`.

```sh
make setup
make build
make importer
make check
```

Install SwiftLint for `make check`. Run checks from a desktop session with
process access to include the AppKit and process tests. To focus on one suite,
run `make test-python ARGS='daemon/tests/test_notify.py'` or
`make test-swift ARGS='--filter PetCoreTests'`.

## License and attribution

Devling is a fork and rebuild of [OpenPets](https://github.com/OpenPetsHQ/openpets). Credit goes to the OpenPets authors for the original project and artwork.

Devling is licensed under the [MIT license](LICENSE), retaining OpenPets’ copyright notice.
