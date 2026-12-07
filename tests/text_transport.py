"""Adapt recorded fake responses to the public platform transport, without HTTP."""
from app.text_service import TextClient


def make_text_client(client=None):
    async def platform(**request):
        if client is None:
            raise AssertionError('Unexpected platform request: supply a test response')
        response = await client.post('https://platform.example/text', json=request)
        payload = response.json()
        choices = payload.get('choices') or []
        choice = choices[0] if choices else {}
        return {'content': choice.get('message', {}).get('content'),
                'finishReason': choice.get('finish_reason', '')}
    return TextClient(platform=platform)
