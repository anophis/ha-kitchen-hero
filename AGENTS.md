# AGENTS.md

Home Assistant custom integration `kitchen_hero`. Private use: no README, no product description or links in this
repository. The API base URL is entered in the config flow, never hard-coded. Code and git in English.

- `api.py` REST client (v1), `coordinator.py` polling (15 min) + change-feed refresh, `todo.py` one to-do entity
  per list (no device, so Assist matches the list name), `calendar.py` meal plan, `meals.py` day/slot parsing,
  `voice.py` sentence triggers, `push.py` signed webhook via Home Assistant Cloud, `bridge.py` optional inbox
  bridge (open items of an Alexa Devices to-do list, offered in the options by name, are copied with an idempotency key from their uid and then
  deleted there; a meal source list is parsed with `meals.split_meal`), `config_flow.py` URL + token, reauth, options.
- Never log the token, webhook secret or list contents.
- `pytest -q` (fake API in `tests/conftest.py`), `ruff check . && ruff format --check .`.
- Release: bump `manifest.json` version and add a `## vX.Y.Z` section to `CHANGELOG.md` (short, user-facing);
  the Release workflow creates tag and release `vX.Y.Z` with that section as notes and syncs older notes.
