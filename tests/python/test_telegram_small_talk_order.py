"""Exercise Telegram's real route admission without a provider or Telegram request."""
from _paths import ROOT, SERVER
import asyncio
import os
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

os.environ['JAVIS_STATE_DIR'] = tempfile.mkdtemp(prefix='tg-small-talk-')
import main
import context_runtime
from capability_registry import CapabilityRegistry
from capability_resolver import DeterministicResolver
from context_compiler import ContextCompiler
from fast_path_runtime import FastPathCanary


async def run():
    root = Path(os.environ['JAVIS_STATE_DIR'])
    settings = {'context_runtime': {'mode': 'canary'}, 'model': {}}
    runtime = context_runtime.ObserveRuntime(root, settings_reader=lambda: settings)
    registry = CapabilityRegistry(root / 'registry')
    brain = root / 'brain'
    brain.mkdir()
    registry.refresh_tools(brain, [], {})
    fast = FastPathCanary(registry, DeterministicResolver(registry), ContextCompiler(registry),
                         runtime, settings_reader=lambda: settings)

    for text, chat_type, local in (
        ('E ăn cơm chưa', 'private', False), ('Hôn e', 'private', False),
        ('E yêu', 'private', True), ('E y', 'private', True), ('Em yêu!', 'private', True),
        ('E yêu', 'group', False),
    ):
        trace = runtime.start_turn('small-talk', str(brain), 'telegram')
        trace.registry_revision = registry.revision(brain)
        def prepare_sources(*args, **kwargs):
            runtime.pin_execution_path(trace, 'sources', None, 'test', 'context_sources')
            return SimpleNamespace(action='use', system_prompt='source prompt', turn_context='')
        adaptive = Mock(prepare=Mock(side_effect=prepare_sources))
        core = AsyncMock(return_value=('Chào anh', 'deepseek-v4.1', 10))
        blocked = AsyncMock(side_effect=AssertionError('small talk reached tool discovery'))
        sess = {'or': None, 'last_used_tools': True}
        meta = {'chat_type': chat_type}
        progress = AsyncMock()
        with patch.object(main, '_FAST_PATH', fast), \
             patch.object(main, '_CONTEXT_RUNTIME', runtime), \
             patch.object(context_runtime, 'current_trace', return_value=trace), \
             patch.object(main.cfgmod, 'read_settings', return_value=settings), \
             patch.object(main, '_get_adaptive_context', return_value=adaptive), \
             patch.object(main, '_fast_path_core', core), \
             patch.object(main, '_api_stream_mcp', blocked), \
             patch.object(main, '_tg_global_javis_summary', return_value=''), \
             patch.object(main, '_schedule_cancel_action', AsyncMock(return_value=None)):
            result = await main._tg_answer_engine(text, meta, progress, chat_id='test', sess=sess,
                brain=str(brain), mcfg={}, prov='openai-compat', kind='api', api_key='fake',
                api_model='deepseek-v4.1')
        assert result['text'] == ('Em nghe đây.' if local else 'Chào anh')
        assert meta['_timing']['fast_path'] is True
        assert not sess['last_used_tools']
        if local:
            core.assert_not_awaited()
            assert meta['_timing']['engine'] == 'local'
        else:
            core.assert_awaited_once()
        adaptive.prepare.assert_not_called()
        blocked.assert_not_called()
        progress.assert_not_called()
        print('ok: no source compilation or tool discovery for', text)


asyncio.run(run())
