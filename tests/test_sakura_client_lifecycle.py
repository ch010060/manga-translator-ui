import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from openai.types.chat import ChatCompletion

from manga_translator.translators.sakura import SakuraTranslator


@pytest.mark.parametrize('error', [None, RuntimeError('request failed'), asyncio.CancelledError()])
def test_request_closes_client_in_owning_loop(error):
    translator = SakuraTranslator()
    response = ChatCompletion(
        id='test', created=0, model='sakura', object='chat.completion',
        choices=[{'index': 0, 'finish_reason': 'stop',
                  'message': {'role': 'assistant', 'content': 'translated'}}],
    )
    loops = []
    closed = []

    class Client:
        def __init__(self, **kwargs):
            self.loop = asyncio.get_running_loop()
            loops.append(self.loop)
            self.chat = SimpleNamespace(completions=SimpleNamespace(
                create=AsyncMock(return_value=response, side_effect=error)))

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            assert asyncio.get_running_loop() is self.loop
            closed.append(self.loop)

    with patch('manga_translator.translators.sakura.openai.AsyncOpenAI', Client):
        for _ in range(2):
            if error is None:
                assert asyncio.run(translator._request_translation(['test'])) == 'translated'
            else:
                with pytest.raises(type(error)):
                    asyncio.run(translator._request_translation(['test']))
    assert len(loops) == 2
    assert loops[0] is not loops[1]
    assert closed == loops
