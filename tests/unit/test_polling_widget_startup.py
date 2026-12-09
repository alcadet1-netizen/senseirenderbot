import asyncio

import pytest

from src.main import run_with_widget_startup


@pytest.mark.asyncio
async def test_polling_starts_without_waiting_for_widget_connection():
    polling_started = asyncio.Event()
    release_widgets = asyncio.Event()
    stop_polling = asyncio.Event()
    async def polling():
        polling_started.set()
        await stop_polling.wait()
    async def widgets():
        await release_widgets.wait()
    task = asyncio.create_task(run_with_widget_startup(polling, widgets))
    try:
        await asyncio.wait_for(polling_started.wait(), 1)
        assert not release_widgets.is_set()
        release_widgets.set()
        stop_polling.set()
        await asyncio.wait_for(task, 1)
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_failed_widget_startup_keeps_polling_alive():
    """Cold free-tier rebuild may fail: widgets are optional, the game is not.

    Regression: a slow telethon bootstrap once killed polling via fail-fast
    and Render went into a restart loop. Widget failure must be logged and
    swallowed; polling finishes normally.
    """
    result = {}

    async def polling():
        await asyncio.sleep(0)
        result['polling_completed'] = True

    async def widgets():
        await asyncio.sleep(0)
        raise RuntimeError('widget bootstrap timed out')

    await asyncio.wait_for(run_with_widget_startup(polling, widgets), 2)
    assert result.get('polling_completed') is True


@pytest.mark.asyncio
async def test_failed_polling_still_propagates_and_cancels_widgets():
    """Polling is the critical path: its failure stays fatal (fail-fast)."""
    stopped = asyncio.Event()

    async def polling():
        await asyncio.sleep(0)
        raise RuntimeError('polling lost connection')

    async def widgets():
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    with pytest.raises(RuntimeError, match='polling lost connection'):
        await asyncio.wait_for(run_with_widget_startup(polling, widgets), 2)
    assert stopped.is_set()


@pytest.mark.asyncio
async def test_stopped_polling_cancels_widget_startup():
    stopped = asyncio.Event()
    async def polling():
        await asyncio.sleep(0)
    async def widgets():
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()
    await run_with_widget_startup(polling, widgets)
    assert stopped.is_set()
