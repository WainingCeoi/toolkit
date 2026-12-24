.DEFAULT_GOAL := help

PORT ?= 8000
FRONTEND_PORT ?= 5173
TEST_SUITE ?= all

.PHONY: help dev init test

help:
	@printf '%s\n' \
	  'Toolkit' \
	  '  make help  Show commands and options (the default).' \
	  '  make dev   Prepare dependencies and start the API and frontend with hot reload.' \
	  '             uv provides Python. Bun runs the frontend.' \
	  '             PORT=8000 and FRONTEND_PORT=5173 select the ports.' \
	  '  make init  Destructive local reset of Git-ignored configuration, data and files.' \
	  '             Previews changes, requires confirmation, and rebuilds without starting the app.' \
	  '  make test  Run both test suites in parallel, then lint, type checks and build.' \
	  '             Shows live progress in a terminal.' \
	  '             TEST_SUITE=all|backend|frontend selects suites.' \
	  '             pytest uses one shared queue with 6 local workers or 3 in CI.' \
	  '             TEST_WORKERS=auto|N|0 sizes both pools by capacity, caps them, or runs serially.' \
	  '             BACKEND_TEST_ARGS="tests/test_cli.py -k gather" filters pytest.' \
	  '             FRONTEND_TEST_ARGS="src/Layout.test.tsx -t navigation" filters Bun.' \
	  '  See docs/getting-started.md for setup, docs/development.md for reset and checks,' \
	  '  and docs/hosting.md for native LAN hosting.'

dev: export PORT := $(PORT)
dev: export FRONTEND_PORT := $(FRONTEND_PORT)

dev init:
	@python3 -B scripts/dev.py $@

test: export TEST_SUITE := $(TEST_SUITE)
test: export TEST_WORKERS := $(TEST_WORKERS)
test: export BACKEND_TEST_ARGS := $(BACKEND_TEST_ARGS)
test: export FRONTEND_TEST_ARGS := $(FRONTEND_TEST_ARGS)
test:
	@python3 -B scripts/run_tests.py
