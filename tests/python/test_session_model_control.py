"""Real SQLite readback and isolation; no production state or network calls."""
from _paths import SERVER  # noqa: F401
from unittest.mock import patch
import pytest
from sessions import SessionStore
from session_model_control import set_model


@pytest.fixture
def data(tmp_path):
    store = SessionStore(tmp_path / 'sessions.db')
    sid = store.create_session(brain='Sunny', title='New tab', channel='web')
    other = store.create_session(brain='Other', title='Other tab', channel='web')
    return store, sid, other


def change(store, sid, provider='openai-oauth', model='gpt-6.1-terra', busy=False):
    return set_model(store, sid, provider, model,
                     provider_exists=lambda p: p == 'openai-oauth', busy=lambda s: busy)


def test_real_save_is_persistent_and_isolated(data):
    store, sid, other = data
    before = store.get_session(other)
    result = change(store, sid)
    assert result['saved'] and result['verified'] and result['ok']
    assert store.get_session(sid)['pinned_model'] == 'gpt-6.1-terra'
    assert store.get_session(other) == before


@pytest.mark.parametrize('kwargs', [{'provider': 'bogus'}, {'model': ''}, {'busy': True}])
def test_reject_without_writing(data, kwargs):
    store, sid, other = data
    before = store.get_session(sid)
    with pytest.raises(ValueError):
        change(store, sid, **kwargs)
    assert store.get_session(sid) == before


def test_agent_and_missing_are_rejected(data):
    store, sid, other = data
    agent = store.create_session(brain='Sunny', channel='agent:javis-core')
    for target in (agent, 'missing'):
        with pytest.raises(ValueError):
            change(store, target)


def test_readback_failure_reports_saved(data):
    store, sid, other = data
    before = store.get_session(sid)
    with patch.object(store, 'get_session', side_effect=[before, before, before, OSError('read error')]):
        result = change(store, sid)
    assert result['saved'] and not result['verified'] and not result['ok']
    assert store.get_session(sid)['pinned_model'] == 'gpt-6.1-terra'


def test_wrong_readback_is_not_success(data):
    store, sid, other = data
    before = store.get_session(sid)
    with patch.object(store, 'get_session', side_effect=[before, before, before, before]):
        result = change(store, sid)
    assert result['saved'] and not result['ok']


def test_catalogue_rejects_unknown_model_without_writing(data):
    store, sid, other = data
    before = store.get_session(sid)
    with pytest.raises(ValueError, match='catalogue'):
        set_model(store, sid, 'openai-oauth', 'gpt-6.1-tera', provider_exists=lambda p: True,
                  busy=lambda s: False, catalog=lambda p: ['gpt-6.1-terra', 'gpt-6-astra'])
    assert store.get_session(sid) == before


def test_catalogue_known_and_unknown(data):
    store, sid, other = data
    ok = set_model(store, sid, 'openai-oauth', 'gpt-6.1-terra', provider_exists=lambda p: True,
                   busy=lambda s: False, catalog=lambda p: ['gpt-6.1-terra'])
    assert ok['ok'] and ok['model_checked'] is True
    unchecked = set_model(store, sid, 'openai-oauth', 'gpt-6-astra', provider_exists=lambda p: True,
                          busy=lambda s: False, catalog=lambda p: [])
    assert unchecked['ok'] and unchecked['model_checked'] is False


def test_clear_returns_tab_to_default(data):
    store, sid, other = data
    change(store, sid)
    result = set_model(store, sid, '', '', provider_exists=lambda p: False, busy=lambda s: False)
    assert result['ok'] and result['cleared'] and result['pinned_model'] is None
    row = store.get_session(sid)
    assert not row['pinned_provider'] and not row['pinned_model']
