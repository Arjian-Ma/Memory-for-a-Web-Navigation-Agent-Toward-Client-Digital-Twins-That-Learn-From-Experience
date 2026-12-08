"""Follow a plan step by step: match the next step to the current page, replay it when allowed, notice when the
run leaves the route, and re-plan from the current page (graph search, no model call)."""
from __future__ import annotations

from browser_agent.redesign.routes import first_line, generic_label, label_line, page_of
from browser_agent.sitemap.keys import page_key

MAX_REPLANS = 3
OFF_ROUTE_REPLAN = 2   # pages in a row off the route before re-planning by itself
MAX_OPEN_CLICKS = 2    # clicks on a control that should reveal a step's text box, before giving up on it
MAX_WAITS = 2          # looks again for a planned control that has not loaded yet


def _norm(text) -> str:
    return ' '.join(str(text or '').split()).casefold()


class PlanTracker:
    def __init__(self, plan: dict, site=None):
        self.plan, self.site = plan, site
        self.position = 0           # index of the next step
        self.reached = 0            # subgoals reached so far
        self.replayed = 0
        self.replans = 0
        self.broken_at = None       # replay: the step that could not be found on its page
        self.left_at_step = None    # the model took another action while the step was available
        self._match = (None, None)
        self.off_route = 0
        self.auto_replans = 0
        self._opener = None         # a clickable control that shows the text box the next step types into
        self.open_clicks = {}       # step number -> clicks on its opener
        self.waits = {}             # step number -> times the page was observed again for its control

    @property
    def steps(self) -> list:
        return self.plan.get('steps') or []

    @property
    def completed(self) -> bool:
        return self.position >= len(self.steps)

    # ------------------------------------------------------------ matching
    def _on_page(self, step: dict, key: str | None) -> bool:
        return step.get('on') in (None, '') or step.get('on') == key

    def control_for(self, step: dict, observation: dict, offered: dict):
        """The offered control that performs this step on the current page, or None."""
        do = step.get('do')
        if do not in ('click', 'fill', 'press', 'select', 'set'):
            return None
        label = _norm(first_line(step.get('label')))
        labels = {c.get('index'): c.get('label') for c in observation.get('controls') or []}
        best = None
        for entry in offered.get('controls') or []:
            if do not in entry.get('actions', []):
                continue
            if do == 'select':
                if step.get('value') and step['value'] in (entry.get('options') or []):
                    return entry
                continue
            full = _norm(labels.get(entry.get('index'), entry.get('label')))
            first = _norm(label_line(labels.get(entry.get('index'), entry.get('label'))))
            if not label:
                continue
            if first == label or full == label:
                rank = 0
            elif label in full:
                rank = 1
            else:
                continue
            if best is None or (rank, len(full)) < best[0]:
                best = ((rank, len(full)), entry)
        return best[1] if best else None

    def opener_for(self, step: dict, observation: dict, offered: dict):
        """For a type or Enter step whose text box is not on the page yet: a clickable control with the step's
        label (Amazon's help search is a button that shows the box). None after MAX_OPEN_CLICKS tries."""
        if step.get('do') not in ('fill', 'press') or self.open_clicks.get(step['n'], 0) >= MAX_OPEN_CLICKS:
            return None
        as_click = {**step, 'do': 'click'}
        clickable = {**offered, 'controls': [c for c in offered.get('controls') or []
                                             if 'click' in c.get('actions', []) and not {'fill', 'press'} & set(c.get('actions', []))]}
        return self.control_for(as_click, observation, clickable)

    def _explore_reached(self, step: dict, key: str | None, observation: dict) -> bool:
        """An explore step is reached on its target page, or on a page with the same name (Amazon shows one page
        at several addresses, e.g. Your Orders)."""
        target = page_of(step.get('to'))
        if target and target == key:
            return True
        to = str(step.get('to') or '')
        name = to.split(' (', 1)[1].rstrip(')') if ' (' in to else ''
        if not name or not key:
            return False
        here = {_norm(observation.get('title'))}
        if self.site:
            here.add(_norm(self.site.title(key)))
        return _norm(name) in here

    def _rename_page(self, old: str | None, new: str | None) -> None:
        """The run reached `old` at the address `new`: later steps and targets use the address actually reached."""
        if not old or not new or old == new:
            return
        for step in self.steps[self.position:]:
            if step.get('on') == old:
                step['on'] = new
        targets = self.plan.get('targets') or []
        self.plan['targets'] = [new if t == old else t for t in targets]

    def _advance_to(self, key: str | None, observation: dict, offered: dict):
        """(step index, control, opener): the next step that can be done on this page. Explore steps already
        reached are passed; a later step that is doable here (its control, or the control that opens its text box,
        is on this page) is preferred over an explore step that is still open."""
        targets = self.plan.get('targets') or []
        while not self.completed and self.steps[self.position].get('do') == 'explore' and \
                self._explore_reached(self.steps[self.position], key, observation):
            self._rename_page(page_of(self.steps[self.position].get('to')), key)
            self.position += 1
        targets = self.plan.get('targets') or []
        for i in range(self.reached, len(targets)):
            if targets[i] and targets[i] == key:
                self.reached = i + 1
        open_explore = None
        for j in range(self.position, len(self.steps)):
            step = self.steps[j]
            if step.get('do') == 'explore':
                if open_explore is None:
                    open_explore = j
                continue
            if not self._on_page(step, key):
                continue
            control = self.control_for(step, observation, offered)
            if control is not None:
                return j, control, None
            opener = self.opener_for(step, observation, offered)
            if opener is not None:
                return j, None, opener
            if j == self.position:
                return j, None, None
        if open_explore is not None:
            return open_explore, None, None
        return (self.position if not self.completed else None), None, None

    def next_step(self, observation: dict, offered: dict) -> dict:
        """The plan's next step as seen from this page. After OFF_ROUTE_REPLAN pages in a row off the route,
        the rest of the route is re-planned from here (graph search, no model call)."""
        view = self._next_step(observation, offered)
        self.off_route = 0 if view.get('on_route') else self.off_route + 1
        if self.off_route >= OFF_ROUTE_REPLAN and self.replans < MAX_REPLANS:
            self.off_route = 0
            if self.replan(observation.get('url')):
                self.auto_replans += 1
                view = self._next_step(observation, offered)
                view['replanned'] = 'The run left the route, so the rest of the route was planned again from this page.'
        return view

    def _next_step(self, observation: dict, offered: dict) -> dict:
        key = page_key(observation.get('url'))
        j, control, self._opener = self._advance_to(key, observation, offered)
        self._match = (j, control)
        goal_pages = self.plan.get('goal_pages') or []
        if j is None:
            return {'n': None, 'status': 'route_completed', 'on_route': key in goal_pages or not goal_pages,
                    'note': 'Every step of the plan was taken. Check this page against finish_when.'}
        step = self.steps[j]
        remaining = self.steps[self.position:]
        on_route = (control is not None or self._opener is not None or step.get('do') == 'explore' or key in goal_pages
                    or any(self._on_page(s, key) for s in remaining if s.get('do') != 'explore'))
        if self.plan.get('mode') == 'replay' and control is None and self._opener is None and step.get('on') == key \
                and self.broken_at is None and step.get('do') != 'explore' and self.waits.get(step['n'], 0) >= MAX_WAITS:
            self.broken_at = step['n']
        view = {'n': step['n'], 'available_here': control.get('index') if control else None, 'on_route': bool(on_route),
                'step': {k: v for k, v in step.items() if k in ('n', 'on', 'do', 'label', 'value', 'to', 'status', 'note') and v not in (None, '')}}
        if self._opener is not None:
            view.update(available_here=self._opener['index'], open_first=True,
                        note=f"The text box for this step is not shown yet. Click '{label_line(self._opener.get('label'))}' "
                             f"(index {self._opener['index']}) to show it, then type into it. Do not use another search box.")
        return view

    # ------------------------------------------------------------ acting
    def replay_action(self, observation: dict, offered: dict) -> dict | None:
        """The step as an action without a model call, when the plan allows replay and the step is here."""
        j, control = self._match
        if j is None:
            return None
        step = self.steps[j]
        if not step.get('replay') or generic_label(step.get('label')):
            return None
        if control is None and self._opener is not None:
            return {'type': 'click', 'index': self._opener['index'], 'label': label_line(self._opener.get('label')),
                    'reason': f"Plan step {step['n']}: click '{label_line(self._opener.get('label'))}' to show its text box first."}
        if control is None:
            return None
        if step['do'] in ('fill', 'set', 'select') and not step.get('value'):
            return None
        action = {'type': step['do'], 'index': control['index'], 'label': label_line(control.get('label')),
                  'reason': f"Plan step {step['n']} of {len(self.steps)} ({self.plan.get('scenario')} plan): "
                            f"{step['do']} '{first_line(step.get('label'))}'."}
        if step['do'] in ('fill', 'set', 'select'):
            action['value'] = step['value']
        if step['do'] == 'press':
            action['key'] = 'Enter'
        return action

    def observe(self, action: dict, *, replayed: bool = False) -> None:
        """After an action: advance past the step it performed, or note that the model left the plan."""
        j, control = self._match
        if j is None or not isinstance(action, dict):
            return
        if self._opener is not None and action.get('type') == 'click' and action.get('index') == self._opener.get('index'):
            n = self.steps[j]['n']
            self.open_clicks[n] = self.open_clicks.get(n, 0) + 1      # the step stays next: now type into the box
            self.replayed += int(replayed)
            return
        if control is not None and action.get('index') == control.get('index') and action.get('type') == self.steps[j]['do']:
            self.position = j + 1
            self.replayed += int(replayed)
        elif control is not None and action.get('type') not in ('done', 'scroll') and self.left_at_step is None:
            self.left_at_step = self.steps[j]['n']

    def should_wait(self, view: dict, observation: dict) -> bool:
        """The next step belongs on this page but neither its control nor its opener is there: the page may still
        be loading it (Amazon adds the help search box after the page appears). True MAX_WAITS times per step."""
        n, step = view.get('n'), view.get('step') or {}
        if not n or view.get('available_here') is not None or step.get('do') not in ('click', 'fill', 'press', 'select', 'set'):
            return False
        if step.get('on') != page_key(observation.get('url')) or self.waits.get(n, 0) >= MAX_WAITS:
            return False
        self.waits[n] = self.waits.get(n, 0) + 1
        return True

    def enforce_field(self, action: dict, observation: dict, offered: dict) -> tuple[dict, dict | None]:
        """When the plan's step types into a named box on this page and the model types into another box (the
        product search instead of the help search), type into the planned box, or first open it."""
        j, control = self._match
        if j is None or not isinstance(action, dict) or action.get('type') != 'fill':
            return action, None
        step = self.steps[j]
        if step.get('do') != 'fill':
            return action, None
        if control is not None and action.get('index') != control.get('index'):
            fixed = {**action, 'index': control['index'], 'label': label_line(control.get('label')),
                     'reason': f"Types into '{label_line(control.get('label'))}', the box plan step {step['n']} names."}
            return fixed, action
        if control is None and self._opener is not None:
            fixed = {'type': 'click', 'index': self._opener['index'], 'label': label_line(self._opener.get('label')),
                     'reason': f"Opens '{label_line(self._opener.get('label'))}', the box plan step {step['n']} types into."}
            return fixed, action
        return action, None

    def replan(self, url: str) -> bool:
        """Re-plan the rest of the route from this page. False when no new route is known."""
        if self.replans >= MAX_REPLANS:
            return False
        from browser_agent.redesign.planners import replan
        new = replan(self.plan, page_key(url), self.site, self.reached)
        self.replans += 1
        if not new:
            return False
        done = self.steps[:self.position]
        self.plan['steps'] = [{**s, 'n': n} for n, s in enumerate(done + new, 1)]
        self.plan['mode'] = 'guide' if not all(s.get('replay') for s in new) else self.plan.get('mode')
        return True

    # ------------------------------------------------------------ views
    def view(self, next_step: dict) -> dict:
        """The plan field shown to the decision agent."""
        steps = [{k: v for k, v in s.items() if k in ('n', 'on', 'do', 'label', 'value', 'to', 'status', 'note') and v not in (None, '')}
                 | ({'done': True} if i < self.position else {}) for i, s in enumerate(self.steps)]
        return {'scenario': self.plan.get('scenario'), 'mode': self.plan.get('mode'), 'subgoals': self.plan.get('subgoals'),
                'goal_pages': self.plan.get('goal_pages'), 'steps': steps[:40], 'avoid': self.plan.get('avoid') or [],
                'finish_when': self.plan.get('finish_when'), 'next_step': next_step}

    def summary(self) -> dict:
        return {'scenario': self.plan.get('scenario'), 'mode': self.plan.get('mode'), 'steps': len(self.steps),
                'steps_taken': self.position, 'replayed': self.replayed, 'replans': self.replans,
                'route_completed': self.completed, 'broken_at': self.broken_at, 'left_at_step': self.left_at_step,
                'auto_replans': self.auto_replans, 'waits_for_controls': sum(self.waits.values()),
                'source_run': self.plan.get('source_run')}
