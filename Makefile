.PHONY: setup setup-signing build importer run demo install-agent uninstall-agent restart-agent status-agent install-mcp-agent uninstall-mcp-agent restart-mcp-agent status-mcp-agent test test-python test-swift check lint lint-python lint-swift complexity complexity-python complexity-swift format assets clean

SWIFT_FLAGS ?= --disable-sandbox
PYTHON_TEST_WORKERS ?= 4
PYTHON_PATHS ?= daemon/pet_daemon daemon/tests scripts
UV_RUN = uv run --project daemon --locked
SWIFT_TESTING_PLUGIN = $(wildcard $(dir $(shell xcrun --find swiftc))../lib/swift/host/plugins/testing/libTestingMacros.dylib)
SWIFT_TEST_FLAGS = $(SWIFT_FLAGS) $(if $(SWIFT_TESTING_PLUGIN),-Xswiftc -load-plugin-library -Xswiftc $(SWIFT_TESTING_PLUGIN))
UV_CACHE_DIR ?= $(CURDIR)/.cache/uv
UV_PYTHON_INSTALL_DIR ?= $(CURDIR)/.cache/uv/python
export UV_CACHE_DIR UV_PYTHON_INSTALL_DIR

setup:
	uv sync --project daemon --locked --python 3.15

setup-signing:
	bash scripts/setup-signing.sh
	$(MAKE) build DEVLING_SIGN_IDENTITY="devling dev"

build:
	CI=true xcrun swift build --package-path overlay -c release $(SWIFT_FLAGS)
	# Replace the executable's inode to preserve macOS signature validation.
	install -m 755 "$$(CI=true xcrun swift build --package-path overlay -c release $(SWIFT_FLAGS) --show-bin-path)/pet-overlay" overlay/.build/pet-overlay.tmp
	mv -f overlay/.build/pet-overlay.tmp overlay/.build/pet-overlay
	python3 scripts/bundle-overlay.py

importer: overlay/.build/debug/AssetImporter

overlay/.build/debug/AssetImporter: overlay/Sources/AssetImporter/main.swift overlay/Package.swift
	CI=true xcrun swift build --package-path overlay $(SWIFT_TEST_FLAGS) --product AssetImporter

run: setup build
	bin/pet-daemon

demo: setup build
	bin/pet-demo $(ARGS)

install-agent: setup build
	daemon/.venv/bin/python -m scripts.pet-agent install

uninstall-agent:
	daemon/.venv/bin/python -m scripts.pet-agent uninstall

restart-agent:
	daemon/.venv/bin/python -m scripts.pet-agent restart

status-agent:
	daemon/.venv/bin/python -m scripts.pet-agent status

install-mcp-agent: setup
	daemon/.venv/bin/python -m scripts.pet-mcp-agent install $(ARGS)

uninstall-mcp-agent:
	daemon/.venv/bin/python -m scripts.pet-mcp-agent uninstall

restart-mcp-agent:
	daemon/.venv/bin/python -m scripts.pet-mcp-agent restart

status-mcp-agent:
	daemon/.venv/bin/python -m scripts.pet-mcp-agent status

ifneq ($(strip $(ARGS)),)
test:
	$(error Use make test-python ARGS=... or make test-swift ARGS=... to select tests)
else
test: test-swift test-python
endif

test-swift: setup
	@desktop=$$($(UV_RUN) python scripts/check-desktop.py) || exit $$?; \
	swift_filter=; \
	if [ "$$desktop" != 1 ]; then \
		echo "Desktop access unavailable; skipping overlay tests."; \
		swift_filter="--skip PetOverlayTests"; \
	fi; \
	CI=true xcrun swift test --package-path overlay $(SWIFT_TEST_FLAGS) $$swift_filter $(ARGS)

test-python: setup
	@ps -ww -axo pid=,ppid=,lstart=,stat=,command= >/dev/null 2>&1 || { \
		echo "Process tests require ps access. Run make test outside the agent sandbox." >&2; \
		exit 1; \
	}
	@desktop=$$($(UV_RUN) python scripts/check-desktop.py) || exit $$?; \
	if [ "$$desktop" = 1 ]; then \
		echo "Desktop access available; running Python tests."; \
	else \
		echo "Desktop access unavailable; skipping desktop tests."; \
	fi; \
	PYTHONPATH=daemon PET_DESKTOP_CHECK=$$desktop $(UV_RUN) python -m pytest $(if $(strip $(ARGS)),$(ARGS),daemon/tests) -n $(PYTHON_TEST_WORKERS) --dist worksteal -v

lint: lint-python lint-swift complexity

lint-python: setup
	$(UV_RUN) ruff check $(PYTHON_PATHS)
	$(UV_RUN) ruff format --check $(PYTHON_PATHS)
	$(UV_RUN) ty check --project daemon $(PYTHON_PATHS)

SWIFT_FRAMEWORK_PATH := $(dir $(shell xcrun --find swiftc))../lib$(if $(DYLD_FRAMEWORK_PATH),:$(DYLD_FRAMEWORK_PATH))

lint-swift:
	cd overlay && DYLD_FRAMEWORK_PATH="$(SWIFT_FRAMEWORK_PATH)" swiftlint lint --strict --no-cache --config .swiftlint.yml

complexity: complexity-python complexity-swift

complexity-python: setup
	$(UV_RUN) ruff check daemon/pet_daemon --select C901,PLR0915 --output-format concise

complexity-swift:
	cd overlay && DYLD_FRAMEWORK_PATH="$(SWIFT_FRAMEWORK_PATH)" swiftlint lint --strict --no-cache --config .swiftlint-complexity.yml

format: setup
	$(UV_RUN) ruff format $(PYTHON_PATHS)

check: lint test
	bash -n scripts/setup-signing.sh
	bash -n scripts/fetch-assets.sh
	bash -n examples/pet-run
	bash -n bin/pet-daemon
	bash -n bin/pet-mcp
	bash -n bin/pet-inspect
	bash -n bin/pet-demo
	bash -n bin/pet-notify
	bash -n scripts/pet-hook
	bash -n scripts/devling
	bash -n scripts/devling-mcp

assets:
	scripts/fetch-assets.sh $(ARGS)

clean:
	swift package --package-path overlay clean
