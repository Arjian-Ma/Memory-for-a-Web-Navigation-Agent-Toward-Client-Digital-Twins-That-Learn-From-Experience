"""One JSON model call with validation and one corrective retry. Tests replace CALLER with a fake model."""
from __future__ import annotations

import json
import time


def _default_caller(messages: list, timeout: float):
    from browser_agent.agents.agent import load_env, model_action
    load_env()
    return model_action('', {}, [], timeout, prompt_messages=messages)


CALLER = _default_caller


class ModelError(RuntimeError):
    def __init__(self, message: str, calls: list):
        super().__init__(message)
        self.calls = calls


def call_json(name: str, system: str, payload, *, validate=None, timeout: float = 45, retries: int = 1,
              messages: list | None = None):
    """Send system + JSON payload; return (validated data, list of call records).

    validate(data) returns the cleaned data or raises ValueError; on ValueError the model sees its reply and
    the error once more."""
    messages = list(messages) if messages else [
        {'role': 'system', 'content': system},
        {'role': 'user', 'content': payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)}]
    calls = []
    for attempt in range(retries + 1):
        start = time.monotonic()
        raw = None
        try:
            data, raw, usage = CALLER(messages, timeout)
            record = {'call': name, 'attempt': attempt + 1, 'usage': usage or {}, 'seconds': round(time.monotonic() - start, 3),
                      'raw': raw}
            calls.append(record)
            if validate:
                data = validate(data)
            record['status'] = 'ok'
            return data, calls
        except ValueError as exc:
            raw = getattr(exc, 'raw_model_response', None) or raw
            if not calls or calls[-1].get('raw') is not raw:
                calls.append({'call': name, 'attempt': attempt + 1, 'usage': getattr(exc, 'model_usage', {}) or {},
                              'seconds': round(time.monotonic() - start, 3), 'raw': raw})
            calls[-1].update(status='invalid', error=str(exc)[:300])
            if attempt == retries:
                raise ModelError(f'{name}: {exc}', calls) from exc
            if raw:
                messages = messages + [{'role': 'assistant', 'content': str(raw)}]
            messages = messages + [{'role': 'user', 'content': f'That reply was rejected: {exc} Return the corrected JSON only.'}]
        except Exception as exc:
            calls.append({'call': name, 'attempt': attempt + 1, 'status': 'error', 'error': str(exc)[:300],
                          'seconds': round(time.monotonic() - start, 3)})
            raise ModelError(f'{name}: {exc}', calls) from exc


def tokens(calls: list) -> dict:
    return {k: sum(((c.get('usage') or {}).get(k) or 0) for c in calls) for k in ('prompt_tokens', 'completion_tokens', 'total_tokens')}
