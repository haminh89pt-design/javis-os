"""Retrieved memory must not force a tool for an unrelated Telegram message."""
from _paths import ROOT, SERVER
import asyncio
import os
import tempfile
from unittest.mock import AsyncMock, patch

os.environ['JAVIS_STATE_DIR'] = tempfile.mkdtemp(prefix='tool-objective-')
import engine

TOOLS = [{'fn': 'javis_search_tools'}, {'fn': 'javis_schedule'}]
MESSAGES = [{'role': 'user', 'content':
    '# Context: retrieved_memory\nNguồn MCP Google Tasks: kiểm tra dữ liệu hôm nay.\n\nThế à'}]


async def run():
    async def probe():
        await asyncio.sleep(0)
        yield engine._tool_requirement(MESSAGES, TOOLS)
        yield engine._schedule_intent_text(MESSAGES)

    async def collect(objective):
        return [event async for event in engine.with_user_objective(probe(), objective)]

    casual, live, schedule = await asyncio.gather(
        collect('Thế à'), collect('Xem Google Tasks hiện có'), collect('Kiểm tra cron đang chạy'))
    assert casual == [None, 'Thế à'], casual
    assert live == ['required', 'Xem Google Tasks hiện có'], live
    assert schedule == ['javis_schedule', 'Kiểm tra cron đang chạy'], schedule
    assert engine._USER_OBJECTIVE.get() is None
    assert engine._tool_requirement(MESSAGES, TOOLS) == 'required'
    stream = engine.with_user_objective(probe(), 'Chào em')
    assert await anext(stream) is None
    await stream.aclose()
    assert engine._USER_OBJECTIVE.get() is None
    print('ok: memory ignored for intent, live requests preserved, concurrent turns and close isolated')

    import main
    async def fake_provider(*args):
        yield {'type': 'intent', 'value': engine._tool_requirement(MESSAGES, TOOLS)}
    with patch.object(main, '_hub_enabled', return_value=False), \
         patch.object(main.mcp_store, 'servers_for_client', return_value=['fake']), \
         patch.object(main.mcp_client, 'discover', AsyncMock(return_value=(TOOLS, {}))), \
         patch.object(engine, 'openai_compat_chat_with_mcp', fake_provider):
        stream = await main._api_stream_mcp('openai-compat', 'fake', 'deepseek', MESSAGES,
                                          user_objective='Thế à')
        assert [e async for e in stream] == [{'type': 'intent', 'value': None}]
    assert engine._USER_OBJECTIVE.get() is None
    print('ok: actual API dispatcher carries the user objective through the lazy provider stream')


asyncio.run(run())
