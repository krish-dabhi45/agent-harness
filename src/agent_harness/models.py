"""Provider endpoints (configured only through the environment) and model discovery from the endpoint's own model list.

OpenAI or any OpenAI-compatible server: OPENAI_API_KEY, optional OPENAI_BASE_URL (official SDK variables).
Anthropic or an Anthropic-compatible server: ANTHROPIC_API_KEY, optional ANTHROPIC_BASE_URL.
API flavour for the openai provider: Responses on api.openai.com, Chat Completions elsewhere;
override with AGENT_HARNESS_OPENAI_API=openai-responses|openai-chat. No model IDs are built in.
"""
import os
from urllib.parse import urlsplit
from .providers import MAX_RETRIES, TIMEOUT, OpenAIProvider, OpenAIChatProvider, AnthropicProvider, error_category, public_url

DEFAULT_URL = {'openai': 'https://api.openai.com/v1', 'anthropic': 'https://api.anthropic.com'}
KEY_ENV = {'openai': 'OPENAI_API_KEY', 'anthropic': 'ANTHROPIC_API_KEY'}
URL_ENV = {'openai': 'OPENAI_BASE_URL', 'anthropic': 'ANTHROPIC_BASE_URL'}
OPENAI_APIS = ('openai-responses', 'openai-chat')
LOOPBACK = ('localhost', '127.0.0.1', '::1')
# Limit fields servers put in their model list, first match wins (verified against each server's docs/agents' code):
# Anthropic max_input_tokens; DeepSeek/Groq context_window; OpenRouter context_length; vLLM max_model_len;
# Mistral max_context_length; Gemini inputTokenLimit. OpenAI's own /v1/models has none.
CONTEXT_FIELDS = ('max_input_tokens', 'context_window', 'context_length', 'max_model_len', 'max_context_length', 'inputTokenLimit')
OUTPUT_FIELDS = ('max_output_tokens', 'max_completion_tokens', 'max_tokens', 'outputTokenLimit', 'top_provider.max_completion_tokens')
# Used only when neither the endpoint nor the operator gives a window; always labelled 'assumed' (same value as Cline/Roo Code).
DEFAULT_CONTEXT = 128_000

def limits(raw):
    """{'context', 'max_output', 'limits_source'} from one model-list entry (dict incl. unknown server fields)."""
    def get(path):
        v = raw
        for k in path.split('.'): v = v.get(k) if isinstance(v, dict) else None
        return v if isinstance(v, int) and not isinstance(v, bool) and v > 0 else None
    out = {}
    for f in CONTEXT_FIELDS:
        if get(f): out.update(context=get(f), limits_source=f'endpoint:{f}'); break
    for f in OUTPUT_FIELDS:
        if get(f): out['max_output'] = get(f); break
    # Anthropic models list: capabilities.context_management.compact_20260112.supported (server-side compaction).
    cm = (raw.get('capabilities') or {}).get('context_management') or {}
    if isinstance(cm, dict) and (cm.get('compact_20260112') or {}).get('supported') is True: out['native_compaction'] = True
    return out

def endpoint(provider):
    if provider not in KEY_ENV: raise ValueError('provider must be openai or anthropic')
    url = os.environ.get(URL_ENV[provider]) or DEFAULT_URL[provider]
    u = urlsplit(url)
    if u.scheme != 'https' and not (u.scheme == 'http' and u.hostname in LOOPBACK):
        raise ValueError(f'{URL_ENV[provider]} must be https (plain http only for localhost)')
    if u.username or u.password or u.query: raise ValueError(f'{URL_ENV[provider]} must not contain credentials or a query string')
    api = 'anthropic'
    if provider == 'openai':
        api = os.environ.get('AGENT_HARNESS_OPENAI_API') or ('openai-responses' if u.hostname == 'api.openai.com' else 'openai-chat')
        if api not in OPENAI_APIS: raise ValueError('AGENT_HARNESS_OPENAI_API must be openai-responses or openai-chat')
    return {'provider': provider, 'api': api, 'base_url': public_url(url)}

def client(provider):
    key = KEY_ENV[provider]
    if not os.environ.get(key): raise ValueError(f'{key} is not configured in this process environment; set it locally, never in chat')
    endpoint(provider)  # validate URL before any request
    if provider == 'openai':
        from openai import AsyncOpenAI
        return AsyncOpenAI(timeout=TIMEOUT, max_retries=MAX_RETRIES)
    from anthropic import AsyncAnthropic
    return AsyncAnthropic(timeout=TIMEOUT, max_retries=MAX_RETRIES)

def provider(name, model):
    """Adapter for the configured endpoint; model must already be validated against list_models."""
    api = endpoint(name)['api']
    cls = {'openai-responses': OpenAIProvider, 'openai-chat': OpenAIChatProvider, 'anthropic': AnthropicProvider}[api]
    return cls(model, client(name))

async def list_models(name, sdk_client=None):
    """All models the endpoint offers (auto-paginated), sorted by id. Raises ValueError with a category on failure."""
    c = sdk_client or client(name)
    try:
        out = []
        async for m in c.models.list():
            # model_dump keeps server-specific extra fields (SDK models allow extras).
            raw = m.model_dump(mode='json')
            item = {'id': m.id, **{k: raw[k] for k in ('display_name', 'owned_by') if raw.get(k) is not None}, **limits(raw)}
            out.append(item)
        return sorted(out, key=lambda m: m['id'])
    except ValueError: raise
    except Exception as exc:
        category, status = error_category(exc)
        raise ValueError(f'cannot list models at {endpoint(name)["base_url"]}: {category}' + (f' (HTTP {status})' if status else '')) from None
    finally:
        if sdk_client is None: await c.close()
