# Telegram human texting Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Telegram bots split chatty answers into up to 3 short bubbles with typing pauses, answer pure small talk with a reaction, and every model gets the human texting style.

**Architecture:** Pure helpers in `server/telegram_bot.py` decide bubbles, delays and reaction-only answers; the end-of-turn delivery in `_handle_turn` uses them. `channel_context.wants_human_style()` replaces the provider gate in `main.py`.

**Tech Stack:** Python 3, httpx MockTransport tests, unittest/pytest (`C:\Users\PC\JavisOS\.venv\Scripts\python.exe -m pytest`).

**Spec:** `docs/superpowers/specs/2026-11-24-telegram-nhan-nhu-nguoi-design.md`

## Global Constraints
- New identifiers in English (`tests/python/test_english_identifiers.py`); prompt text in English; no em dash anywhere.
- Max 3 bubbles; split only "conversational" answers: 2+ paragraphs, total <= 700 chars, no list/numbered/heading/code fence/table line, not an error reply.
- Per-bubble typing delay 0.8 to 2.5 s by length, total added delay <= 5 s.
- Buttons (reply_markup) on the LAST bubble; group quote (reply_parameters) on the FIRST bubble only; forum thread on every bubble.
- Env `JAVIS_TG_HUMAN_SPLIT` (default on; `0/false/no/off` turns splitting off). Reaction answers respect `JAVIS_TG_REACTION`.
- Data/report answers stay one message; owner bot keeps trace line and Stop button.

## Review Focus
- Answer with a fenced code block containing blank lines must never split (fence detection).
- Two paragraphs where one starts with `1.` or `- ` must stay one message.
- A reaction that Telegram rejects must fall back to sending the emoji as text (no silent drop).
- Splitting must disable edit-in-place so the first bubble is not lost into the status message.
- Answer with files attached still sends files after the bubbles.

---

### Task 1: Pure helpers

**Files:**
- Modify: `server/telegram_bot.py` (module-level, near `TYPING_MOI_GIAY`)
- Test: `tests/python/test_tg_human_texting.py` (new)

**Interfaces:**
- Produces: `split_human_bubbles(text: str, max_bubbles: int = 3, max_chars: int = 700) -> list[str]` (returns `[text]` when not conversational); `bubble_typing_delay(text: str) -> float`; `reaction_only_emoji(text: str) -> str | None`; constant `REACTION_ONLY_EMOJI`; `human_split_enabled() -> bool`.

- [ ] Step 1: tests: two short paragraphs -> 2 bubbles; five paragraphs -> 3 bubbles, tail joined with blank line; bullet/numbered/heading/fence/table/long (>700) -> one item equal to input; single paragraph -> one; `bubble_typing_delay("hi") == 0.8`, very long -> 2.5; `reaction_only_emoji("❤️")` -> "❤" (variation selector stripped), `"👍 ok"` -> None; env off -> `human_split_enabled()` False.
- [ ] Step 2: run, expect ImportError.
- [ ] Step 3: implement. Delay = clamp(0.8 + len/60, 0.8, 2.5). Emoji set: 👍 ❤ 🔥 🥰 👏 😁 🙏 👌 😍 🤗 😘 🤝 (all valid Telegram reactions).
- [ ] Step 4: run, expect PASS.

### Task 2: Deliver bubbles at end of turn

**Files:**
- Modify: `server/telegram_bot.py` `_handle_turn` delivery block (`_reply_timed`, `_can_edit_in_place`)
- Test: `tests/python/test_tg_human_texting.py`

**Interfaces:**
- Consumes: Task 1 helpers. Produces: `TelegramBot._send_bubbles(client, chat, bubbles, *, reply_markup, reply_to_message_id, thread_id) -> bool` (fell_back flag).

- [ ] Step 1: tests with mock client and patched `telegram_bot.asyncio.sleep`: owner bot, answer "Chào anh.\n\nEm đây." -> two trailing sendMessage with texts in order, `sendChatAction` between them, no edit-in-place of answer text; reply_markup only on last; group chat in human mode quotes only first; env off -> one sendMessage; bullet answer -> one sendMessage.
- [ ] Step 2: run, expect FAIL.
- [ ] Step 3: compute `bubbles = split_human_bubbles(reply) if human_split_enabled() and not _is_error_reply else [reply]`; add `len(bubbles) == 1` to `_can_edit_in_place`; `_reply_timed` sends via `_send_bubbles` when more than one. Total sleep capped at 5 s.
- [ ] Step 4: run Task 1+2 tests and `test_tg_edit_in_place.py`, `test_tg_human_mode.py`: PASS.

### Task 3: Reaction-only answers

**Files:** Modify `server/telegram_bot.py` (delivery block, new `_react_any`); Test: same file.

**Interfaces:** Produces `TelegramBot._react_any(client, chat, message_id, emoji) -> bool` (ignores `giau_trang_thai`, honors `JAVIS_TG_REACTION`).

- [ ] Step 1: tests: answer "❤️" with message_id -> `setMessageReaction` with ❤, no sendMessage of the answer; human mode bot too; reaction call returns ok=false -> emoji sent as text; no message_id -> sent as text.
- [ ] Step 2: run, FAIL. Step 3: implement before the in-place/send branch, only when no files and no reply_markup. Step 4: PASS.

### Task 4: Prompt for every model

**Files:** Modify `server/channel_context.py` (`HUMAN_TEXTING_STYLE`, new `wants_human_style(channel: str) -> bool`), `server/main.py` (both `_TG_HUMAN_STYLE_PROVIDERS` uses); Test: same file.

- [ ] Step 1: tests: `wants_human_style("telegram")` True, `"dashboard"` False; `HUMAN_TEXTING_STYLE` mentions "own short paragraph" and "single emoji"; `"_TG_HUMAN_STYLE_PROVIDERS"` absent from `server/main.py` source.
- [ ] Step 2: FAIL. Step 3: implement; add two English lines: casual chat writes each idea as its own short paragraph (1 to 3), sent as separate bubbles; a pure thanks/ok/affection message may be answered with a single emoji alone; reports and lists stay one compact block. Step 4: PASS plus `test_prompt_budget.py`, `test_core_prompt_english.py`.

### Task 5: Wrap up
- [ ] `changelog.d/telegram-human-texting.md` (bump: minor, vi/en), `python tools/release.py check`.
- [ ] Full Telegram test sweep `tests/python/test_t*g*.py` + english identifiers test green.
- [ ] Commit, merge into local running branch, restart server only with owner's go.
