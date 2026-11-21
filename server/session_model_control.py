"""Owner tool service: pin an ordinary web tab without changing provider state."""


def set_model(store, sid, provider, model, *, provider_exists, busy, catalog=None):
    """Pin (or, with provider and model both empty, unpin) one web tab.

    `catalog(provider)` returns the saved model list of that provider; a non-empty list must contain `model`,
    an empty one means the catalogue is unknown and the model is accepted unchecked (`model_checked: False`)."""
    row = store.get_session(sid)
    if not row or row.get('archived') or (row.get('channel') or 'web') != 'web':
        raise ValueError('only an existing ordinary web chat can be changed')
    if busy(sid):
        raise ValueError('target chat is busy')
    provider, model = (provider or '').strip(), (model or '').strip()
    clear = not provider and not model
    checked = None
    if not clear:
        if not provider or not model or not provider_exists(provider):
            raise ValueError('valid provider and nonempty model are required')
        known = list(catalog(provider) or []) if catalog else []
        if known and model not in known:
            raise ValueError(f'model {model} is not in the {provider} catalogue: ' + ', '.join(known[:20]))
        checked = bool(known)
    if not store.set_pinned_model(sid, provider, model):
        raise ValueError('session no longer exists')
    want = (None, None) if clear else (provider, model)
    # A successful write must not be reported as an unqualified failure if readback fails.
    result = {'ok': False, 'saved': True, 'verified': False, 'scope': 'session', 'cleared': clear}
    if checked is not None:
        result['model_checked'] = checked
    try:
        after = store.get_session(sid) or {}
        got = (after.get('pinned_provider') or None, after.get('pinned_model') or None)
        result.update(pinned_provider=got[0], pinned_model=got[1])
        result['verified'] = got == want
        result['ok'] = result['verified']
        if not result['verified']:
            result['error'] = 'saved, but readback differs; inspect before retrying'
    except Exception:
        result['error'] = 'saved, but readback failed; inspect before retrying'
    return result


def reasoning_for_session(row, provider, default):
    """Use a tab preference on its selected provider; fallback cards retain their defaults."""
    from engine import REASONING_LEVELS
    row = row or {}
    level = row.get('pinned_reasoning')
    if (row.get('channel') or 'web') != 'web':
        return default
    if row.get('pinned_provider') and row['pinned_provider'] != provider:
        return default
    return level if level in REASONING_LEVELS else default


def set_effort(store, sid, effort, *, busy):
    """Validate, persist and read back one tab's effort. Empty string clears the override."""
    from engine import REASONING_LEVELS
    row = store.get_session(sid)
    if not row or row.get('archived') or (row.get('channel') or 'web') != 'web':
        raise ValueError('only an existing ordinary web chat can be changed')
    if busy(sid):
        raise ValueError('target chat is busy')
    if not isinstance(effort, str) or (effort and effort not in REASONING_LEVELS):
        raise ValueError('invalid effort; choose ' + ', '.join(REASONING_LEVELS))
    want = effort or None
    if not store.set_pinned_reasoning(sid, want):
        raise ValueError('session no longer exists')
    result = {'ok': False, 'saved': True, 'verified': False, 'scope': 'session'}
    try:
        after = store.get_session(sid) or {}
        result['pinned_reasoning'] = after.get('pinned_reasoning')
        result['verified'] = bool(after) and result['pinned_reasoning'] == want
        result['ok'] = result['verified']
        if not result['verified']:
            result['error'] = 'saved, but readback differs; inspect before retrying'
    except Exception:
        result['error'] = 'saved, but readback failed; inspect before retrying'
    return result
