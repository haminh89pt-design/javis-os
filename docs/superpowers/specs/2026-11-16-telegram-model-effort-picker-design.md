# Telegram /model: pick reasoning level, pinned shortcut models (short design)

## Intent
The owner switches model from Telegram on a phone. Today `/model` is provider -> model list -> pinned, and the reasoning level is one global value (`model.telegram.reasoning`) they cannot change from the chat. They want to pick the level right after the model, and to reach their five everyday models without paging through providers.

## Goals
- After a model is chosen in `/model`, show a row of level buttons; the choice is stored for THIS chat only.
- The first `/model` screen shows shortcut buttons: Opus 5.5, Sonnet 5.5, Astra 6, Terra 6.1, Hydrogen. A shortcut goes straight to the level step. The provider list stays below them.
- Hydrogen shows its three variants (low, medium, high) as the level step, because Antigravity carries the level inside the model id.

## Non-goals / anti-goals
- No change to the main model, the web, other Telegram chats, or the fallback/reroute rules (hard-locked, see memory).
- No new provider logic. No auto switching of model on error.

## Constraints
- Telegram `callback_data` is at most 64 bytes.
- Pins are per chat (`model.telegram_chats[chat_key]`); `/model theo` must also clear the stored level.
- Only levels the model supports are offered (Codex reports `supported_reasoning_efforts`).

## Decided (owner)
- Chosen level is the BASE level. The adaptive effort (`_tg_effort_adaptive`) keeps lowering or raising it per message, as it does now.

## Approaches
1. Store `reasoning` in the per-chat pin (`telegram_chats[chat_key]`) and read it where the turn picks effort (`main.py` ~27731), before the adaptive step. Chosen: smallest change, matches how pins already work, and `/model theo` clears it for free.
2. Keep the global `model.telegram.reasoning` and just add buttons to set it. Rejected: one chat's choice would change every Telegram chat.
3. Encode the level into a new model id per provider. Rejected: only Antigravity works that way.

## Left to the builder (my calls, marked)
- Level set offered: low, medium, high, xhigh, filtered by provider support; `off` and `ultra` not shown (my call).
- Shortcut model ids are resolved through the existing `_tg_provider_cho_model`, so they follow whichever provider is connected (my call).
- Tests next to the existing Telegram menu tests; a changelog fragment in `changelog.d/`.
