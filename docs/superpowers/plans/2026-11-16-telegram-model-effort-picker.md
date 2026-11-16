# Telegram /model effort picker Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** In the Telegram `/model` menu, pick a reasoning level right after the model (stored per chat), and show five shortcut models (Opus 5.5, Sonnet 5.5, Astra 6, Terra 6.1, Hydrogen) on the first screen.

**Architecture:** The level lives in the existing per-chat pin `model.telegram_chats[chat_key]` as an optional `reasoning` field. `_tg_answer_engine` reads it as the base level before the adaptive step, which is unchanged. New inline callbacks `mr:`, `mk:`, `mh:` drive the level step and shortcuts; `ms:` now ends in the level step.

**Tech Stack:** Python 3 (FastAPI app in `server/main.py`), Telegram inline keyboards, repo test style `tests/python/test_*.py` run with `python tests/run.py <name>`.

**Spec:** `docs/superpowers/specs/2026-11-16-telegram-model-effort-picker-design.md`

## Global Constraints

- Level buttons offered: `low, medium, high, xhigh` only (never `off`, `ultra`), filtered to what the model supports.
- Storage is per chat in `model.telegram_chats[chat_key]`; never touch `model.main`, web chats, other chats.
- `/model theo` clears the pin AND the level; `/model ghim` keeps the level.
- Do not touch fallback/reroute logic (hard-locked, owner memory).
- Adaptive effort (`_tg_effort_adaptive`) keeps running after the base level is chosen.
- Telegram `callback_data` is at most 64 bytes.
- Reply text via `localefmt.chu(vi, en)`; no em dash in any text.
- Do not edit or revert the owner's uncommitted changes in `main.py` / `telegram_bot.py`; stage only the hunks this plan adds.

## Review Focus

- Picking a different model after a level was set drops the old level (it may be unsupported by the new model).
- A Codex model whose `codex_models.efforts_for(model)` omits `xhigh` never shows an `xhigh` button.
- `mr:` tapped from an old message when the chat has no pin writes nothing and alerts.
- A shortcut whose provider is not connected is hidden; a stale `mk:`/`mh:` tap alerts instead of pinning.
- `/model theo` in chat A leaves chat B's level untouched.

---

### Task 1: Per-chat level storage

**Files:**
- Modify: `server/model_routing.py:405-416`
- Test: `tests/python/test_telegram_model_effort.py` (create)

**Interfaces:**
- Produces: `telegram_reasoning(m: dict, chat_key: str) -> str` (a value in `LEVELS` or `""`); `set_telegram_reasoning(m: dict, chat_key: str, level: str) -> bool` (False and no write when the chat has no pin; `level=""` clears); `set_telegram_pin(...)` now keeps `reasoning` only when provider and model are unchanged, else drops it. `telegram_pin` is unchanged (still returns only provider and model).

- [ ] **Step 1: Write the failing test** in the new file, same header style as `tests/python/test_telegram_model_menu.py` (`check(name, cond)`, `_fails`, final exit code). Assertions:
  - after `set_telegram_pin(m, "1", "openai-oauth", "gpt-6.1-terra")` and `set_telegram_reasoning(m, "1", "high")`: `telegram_reasoning(m, "1") == "high"`, `telegram_pin(m, "1") == {"provider": "openai-oauth", "model": "gpt-6.1-terra"}`.
  - same call again with the same pair keeps `"high"`; `set_telegram_pin(m, "1", "openai-oauth", "gpt-6-astra")` gives `telegram_reasoning(m, "1") == ""`.
  - `set_telegram_reasoning(m, "2", "high") is False` and `"2" not in m.get("telegram_chats", {})`.
  - `set_telegram_reasoning(m, "1", "ultra")` returns False and keeps the old value (invalid level).
  - `set_telegram_pin(m, "1", "", "")` removes the chat, so `telegram_reasoning(m, "1") == ""`, and chat `"3"` pinned earlier with `medium` still returns `medium`.
- [ ] **Step 2: Run** `python tests/run.py telegram_model_effort` → FAIL (`telegram_reasoning` not defined).
- [ ] **Step 3: Implement** the three signatures above in `server/model_routing.py` beside `telegram_pin`. Valid levels are `{"low","medium","high","xhigh"}` (a module constant `TG_LEVELS`).
- [ ] **Step 4: Run** the same command → PASS.
- [ ] **Step 5: Commit** `git add server/model_routing.py tests/python/test_telegram_model_effort.py && git commit -m "feat: per-chat Telegram reasoning level in the model pin"`

### Task 2: Level and shortcut keyboards

**Files:**
- Modify: `server/main.py` (next to `_model_provider_kb`, ~28758-28806; `_model_header` ~28826)
- Test: `tests/python/test_telegram_model_effort.py`

**Interfaces:**
- Consumes: Task 1 `telegram_reasoning`.
- Produces:
  - `_TG_SHORTCUTS = (("opus", "Opus 5.5", "anthropic-cli"), ("sonnet", "Sonnet 5.5", "anthropic-cli"), ("astra", "Astra 6", "openai-oauth"), ("terra", "Terra 6.1", "openai-oauth"))` (key, label, provider). The key doubles as the name token; no model id is written in code (owner: shortcuts take each provider's own default, 2026-11-16).
  - `async _tg_shortcut_model(provider: str, token: str) -> str`: the model id this shortcut pins, "" when none matches. Order: `model.defaults[provider].model` from settings if its lowercase contains `token`; else the first id in `_TG_MODEL_LISTS[provider]` (loaded with `_tg_models_for` when missing) whose lowercase contains `token`; for `anthropic-cli` an exact alias `token` in that list also matches. A shortcut button is shown only when this returns a non-empty id.
  - `_tg_levels_for(provider: str, model: str) -> list[str]`: `[]` for `antigravity-cli` (level is inside the model id, no level step); for `openai-oauth` the intersection of `codex_models.efforts_for(model)` with `TG_LEVELS` when that list is non-empty; otherwise `["low","medium","high","xhigh"]`.
  - `_model_level_kb(provider: str, model: str, current: str) -> dict`: one row of `mr:<level>` buttons (current one marked `✓ `), a `mr:-` button "Tự động" that clears, and a row `‹ Model`, `✕ Đóng` (`mp:<provider>`, `mx`).
  - `_model_hydrogen_kb(current_model: str) -> dict`: three `mh:low|medium|high` buttons for `gemini-4-hydrogen-<level>`, current marked, plus `‹ Quay lại` = `mp:back`.
  - `_model_provider_kb()` gains a first row set of shortcut buttons `mk:<key>` (2 per row) and `mk:hydrogen`; a shortcut is shown only when its provider passes `_tg_prov_ready` (hydrogen: `antigravity-cli`).
  - `_model_header(chat_key)` adds one line `Mức suy luận: <level>` / `Reasoning: <level>` when the chat has a stored level.

- [ ] **Step 1: Write the failing tests** (same file, using the patch-the-module pattern of `test_telegram_model_menu.py`):
  - `_tg_levels_for("antigravity-cli", "gemini-4-hydrogen-low") == []`.
  - `_tg_levels_for("anthropic-cli", "opus") == ["low","medium","high","xhigh"]`.
  - with `codex_models._EFFORTS["gpt-6.1-terra"] = ["low","medium","high"]` patched in: `_tg_levels_for("openai-oauth","gpt-6.1-terra") == ["low","medium","high"]`.
  - `_model_level_kb("openai-oauth","gpt-6.1-terra","high")` has a button with text starting `✓` and callback `mr:high`, a `mr:-` button, and every `callback_data` is at most 64 bytes.
  - `_tg_shortcut_model("openai-oauth", "terra")` returns `gpt-6.1-terra` when the list is `["gpt-6-astra","gpt-6.1-terra"]`, prefers `model.defaults["openai-oauth"].model` when that contains `terra`, and returns `""` when nothing contains it.
  - `_model_provider_kb()` with `_tg_prov_ready` patched true and `_tg_models_for` patched (as in the existing test) to return `{"anthropic-cli": ["opus","sonnet"], "openai-oauth": ["gpt-6-astra","gpt-6.1-terra"], "antigravity-cli": ["gemini-4-hydrogen-low"]}` contains `mk:opus`, `mk:sonnet`, `mk:astra`, `mk:terra`, `mk:hydrogen` before any `mp:` button; with `anthropic-cli` not ready it lacks `mk:opus` and `mk:sonnet`.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** the signatures above. Shortcut rows are built before the provider rows inside `_model_provider_kb`; reuse the existing `✓` marking idea (compare `_tg_model_hieu_luc` model).
- [ ] **Step 4: Run** → PASS, and run `python tests/run.py telegram_model_menu` → still PASS.
- [ ] **Step 5: Commit** `git commit -m "feat: level keyboard and shortcut buttons for /model"` (stage only this task's hunks).

### Task 3: Callbacks

**Files:**
- Modify: `server/main.py` `_tg_callback` branch for `ms:` (~30043-30064); add `mk:`, `mr:`, `mh:` branches next to it; `/model ghim` branch (~30143) keeps the level.
- Test: `tests/python/test_telegram_model_effort.py`

**Interfaces:**
- Consumes: Task 1 `set_telegram_reasoning`, `telegram_reasoning`; Task 2 `_model_level_kb`, `_model_hydrogen_kb`, `_tg_levels_for`, `_TG_SHORTCUTS`.
- Produces callbacks (all return `{"text","reply_markup","alert"}` dicts like the `ms:` branch):
  - `ms:<pid>:<i>`: pins the model as today via `_tg_dat_model`; if `_tg_levels_for(pid, mdl)` is non-empty, reply with `_model_level_kb(...)` and text "Chọn mức suy luận", else the existing confirmation text.
  - `mk:<key>`: for `hydrogen` reply with `_model_hydrogen_kb`, no pin yet; for other keys resolve the model with `await _tg_shortcut_model(provider, key)`, pin `(provider, model)` like `ms:` and reply with the level step. Unknown key, provider not ready, or empty model: `{"alert": ...}` and no write.
  - `mh:<low|medium|high>`: pin `antigravity-cli` / `gemini-4-hydrogen-<level>`; reply with a confirmation, no level step. Not ready or bad level: alert, no write.
  - `mr:<level>` / `mr:-`: `set_telegram_reasoning(s["model"], chat_key, level or "")`, write settings, reply "✅ Mức suy luận: <level>" (or "Tự động"). When it returns False (no pin): `{"alert": "Chưa ghim model - gõ /model lại"}`, no write.

- [ ] **Step 1: Write the failing tests** using `asyncio` and `patch.object(main.cfgmod, "read_settings"/"write_settings")` as in `tests/python/test_telegram_priorities.py:175`, with `_tg_prov_ready` patched true:
  - with `main._TG_MODEL_LISTS["openai-oauth"] = ["gpt-6-astra", "gpt-6.1-terra"]`, `await main._tg_callback("mk:terra", "1")` writes a pin `{"provider":"openai-oauth","model":"gpt-6.1-terra"}` for chat `"1"` only and returns a keyboard with `mr:` buttons.
  - then `await main._tg_callback("mr:high", "1")` stores `high`; `await main._tg_callback("mr:high", "2")` returns an alert and does not write.
  - `await main._tg_callback("mh:medium", "1")` pins `gemini-4-hydrogen-medium` on `antigravity-cli` and the stored level for chat `"1"` is `""`.
  - `await main._tg_callback("mk:zzz", "1")` returns an alert and writes nothing.
  - `/model theo` through `main._tg_command("model", "theo", chat="1")` clears the level while chat `"3"` keeps `medium`.
  - `/model ghim` with a stored level keeps the level.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** the branches. `/model ghim` already calls `_tg_dat_model` with the same pair, which Task 1 keeps; `/model theo` already pops the entry. Add the stale-index guard pattern from the `ms:` branch for `mk:`.
- [ ] **Step 4: Run** → PASS; also `python tests/run.py ghim_model_telegram` and `python tests/run.py telegram_priorities` → still PASS (the existing check at `test_ghim_model_telegram.py:132` looks for the literal `_tg_dat_model(s, pid, mdl, chat_key)` in the callback source, so keep that call text).
- [ ] **Step 5: Commit** `git commit -m "feat: /model level step and shortcut callbacks"` (own hunks only).

### Task 4: The turn uses the stored level

**Files:**
- Modify: `server/main.py:27729-27733` (`_tg_answer_engine`)
- Test: `tests/python/test_telegram_model_effort.py`

**Interfaces:**
- Consumes: Task 1 `telegram_reasoning`.
- Produces: `_tg_base_level(mcfg: dict, chat_key: str, current: str) -> str` returning the chat's stored level, else the global `model.telegram.reasoning`, else `current`. `_tg_answer_engine` calls it with `str(chat_id)` where it now reads `_r_tg`; the adaptive step after it is untouched.

- [ ] **Step 1: Write the failing test**: with `mcfg = {"telegram_chats": {"1": {"provider": "openai-oauth", "model": "gpt-6.1-terra", "reasoning": "high"}}, "telegram": {"reasoning": "low"}}`, `_tg_base_level(mcfg, "1", "medium") == "high"`, `_tg_base_level(mcfg, "2", "medium") == "low"` (global fallback), and with no `telegram` key `_tg_base_level({}, "2", "medium") == "medium"`.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** `_tg_base_level` beside `_tg_effort_adaptive` and replace the `_r_tg` lookup (`main.py:27731`) with a call to it; pass the settings model dict the code already reads there.
- [ ] **Step 4: Run** → PASS; `python tests/run.py telegram_priorities` and `python tests/run.py telegram_turn_speed` still PASS.
- [ ] **Step 5: Commit** `git commit -m "feat: Telegram turns start from the chat's chosen reasoning level"` (own hunks only).

### Task 5: Changelog and final check

**Files:**
- Create: `changelog.d/telegram-model-effort-picker.md`

- [ ] **Step 1: Write the fragment** in the format of `changelog.d/tab-reasoning-control.md`: `bump: minor`, title `Pick reasoning level and shortcut models in the Telegram /model menu`, `## vi` / `### Thêm mới` and `## en` / `### Added` bullets (one each, no em dash).
- [ ] **Step 2: Run** `python tests/run.py telegram_model_effort`, `telegram_model_menu`, `ghim_model_telegram`, `telegram_priorities`, `telegram_turn_speed` → all PASS.
- [ ] **Step 3: Commit** `git add changelog.d/telegram-model-effort-picker.md && git commit -m "docs: changelog for the Telegram effort picker"`

## Self-review notes

- Spec coverage: level step (Tasks 2-3), per-chat storage (1), shortcuts incl. Hydrogen variants (2-3), adaptive stays (4), `/model theo` (1, 3), no change to main/web/fallback (constraints).
- Shortcut ids are resolved from the provider's own default/list at render and tap time (owner chose this over fixed ids), so the labels "Opus 5.5" etc. are fixed text while the id follows what the provider offers.
