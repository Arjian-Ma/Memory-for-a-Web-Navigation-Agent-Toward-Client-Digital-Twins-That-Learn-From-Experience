"""Replay the remembered route of a judged pass of the exact same task.

When memory is on and a retrieved memory is a pass of the same task (same goal, constraints optional), the agent
takes that route's next step itself whenever the current page is the step's page and the same control is offered,
without asking the model. When the step is not available (the page differs, the control is missing, or the step
needs typed input), the model decides, with the remembered next step shown as memory_route.
"""
from __future__ import annotations

import re
from urllib.parse import urlsplit

SAME_TASK = 0.85


def _norm(text) -> str:
    return ' '.join(str(text or '').split()).casefold()


def step_label(step: dict) -> str:
    """The clicked control's label: routes store either the label or "click on 'Label' (succeeded)"."""
    target = str(step.get('target') or '')
    quoted = re.search(r"'([^']+)'", target)
    return (quoted.group(1) if quoted else target).strip()


def same_task(goal: str, other: str) -> bool:
    from browser_agent.memory.outcome_memory import similarity
    from browser_agent.memory.simple_memory import core_goal
    return max(similarity(goal, other), similarity(core_goal(goal), core_goal(other))) >= SAME_TASK


class RouteReplay:
    def __init__(self, goal: str, memories: list | None):
        self.memory, self.steps, self.position, self.replayed = None, [], 0, 0
        for memory in memories or []:
            if memory.get('judge_verdict') != 'pass' or not same_task(goal, memory.get('goal', '')):
                continue
            steps = [s for s in (memory.get('successful_route') or {}).get('steps') or []
                     if s.get('action') not in (None, 'done', 'scroll')]
            if steps and (not self.steps or len(steps) < len(self.steps)):
                self.memory, self.steps = memory, steps

    @property
    def active(self) -> bool:
        return bool(self.steps) and self.position < len(self.steps)

    def _control(self, step: dict, observation: dict, offered: dict):
        """The offered control on the current page that the step used, or None."""
        if urlsplit(observation.get('url') or '').path != (step.get('page_path') or ''):
            return None
        label = _norm(step_label(step))
        offered_by_index = {c.get('index'): c for c in offered.get('controls') or []}
        if step.get('action') == 'select':
            option = step.get('selected_option')
            for c in offered.get('controls') or []:
                if 'select' in c.get('actions', []) and option and option in (c.get('options') or []):
                    return c
            return None
        if step.get('action') != 'click' or not label:
            return None
        candidates = []
        for c in observation.get('controls') or []:
            entry = offered_by_index.get(c.get('index'))
            if not entry or 'click' not in entry.get('actions', []):
                continue
            full, first = _norm(c.get('label')), _norm(str(c.get('label') or '').split('\n')[0])
            if first == label or full == label:
                candidates.append((0, len(full), c))
            elif label in full:
                candidates.append((1, len(full), c))
        return min(candidates, key=lambda x: x[:2])[2] if candidates else None

    def _find(self, observation: dict, offered: dict):
        # The next step, or a later one if the agent already got further (e.g. the model took a step itself).
        for j in range(self.position, len(self.steps)):
            control = self._control(self.steps[j], observation, offered)
            if control is not None:
                return j, control
        return None, None

    def hint(self, observation: dict, offered: dict) -> dict | None:
        if not self.steps:
            return None
        if self.position >= len(self.steps):
            return {'memory_id': self.memory.get('memory_id'), 'status': 'route_completed',
                    'note': 'All steps of the remembered passing route were taken. This is where that attempt finished: '
                            'if this page is what the task asks for, finish with done.'}
        j, control = self._find(observation, offered)
        nxt = self.steps[self.position]
        return {'memory_id': self.memory.get('memory_id'), 'task_id': self.memory.get('task_id'),
                'step': self.position + 1, 'of': len(self.steps), 'next_step': f"{nxt.get('action')} '{step_label(nxt)}'",
                'available_here': {'index': control.get('index'), 'label': ' '.join(str(control.get('label')).split())[:80]} if control else None,
                'note': 'A judged pass of this exact task took this route. Take its next step when it is available here.'}

    def next_action(self, observation: dict, offered: dict) -> dict | None:
        """The remembered step as an action on this page, or None when the model should decide."""
        if not self.active:
            return None
        j, control = self._find(observation, offered)
        if control is None:
            return None
        step = self.steps[j]
        self.position, self.replayed = j + 1, self.replayed + 1
        action = {'type': step['action'], 'index': control['index'],
                  'reason': f"Following the remembered route of a judged pass of this task "
                            f"(memory {str(self.memory.get('memory_id'))[:8]}), step {j + 1} of {len(self.steps)}: "
                            f"{step['action']} '{step_label(step)}'."}
        if step['action'] == 'select':
            action['value'] = step.get('selected_option')
        return action

    def observe(self, observation: dict, action: dict) -> None:
        """The model acted: advance when it took the remembered next step itself."""
        if not self.active or not isinstance(action, dict):
            return
        step = self.steps[self.position]
        controls = {c.get('index'): c for c in observation.get('controls') or []}
        chosen = controls.get(action.get('index')) or {}
        if action.get('type') == step.get('action') and _norm(step_label(step)) in _norm(chosen.get('label')):
            self.position += 1

    def summary(self) -> dict | None:
        if not self.steps:
            return None
        return {'memory_id': self.memory.get('memory_id'), 'task_id': self.memory.get('task_id'),
                'route_steps': len(self.steps), 'steps_replayed': self.replayed, 'route_completed': self.position >= len(self.steps)}
