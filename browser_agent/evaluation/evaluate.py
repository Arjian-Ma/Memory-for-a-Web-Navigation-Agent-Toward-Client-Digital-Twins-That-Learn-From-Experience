"""Evaluate a saved agent run against a specified expected cart."""
from __future__ import annotations

from browser_agent.paths import ROOT as PROJECT_ROOT
import argparse
from collections import Counter
import json
from pathlib import Path


def evaluate(record: dict, *, product_id: str = 'blue-mug', size: str = '12 oz', quantity: int = 1, expected_cart: list | None = None) -> dict:
    """Check captured final cart, independently of what the agent said.

    A missing/unreadable cart is unknown (None), not a confirmed failure.
    """
    expected = expected_cart if expected_cart is not None else [{'id': product_id, 'size': size, 'quantity': quantity}]
    if not isinstance(expected, list) or not all(isinstance(item, dict) and isinstance(item.get('id'), str) and isinstance(item.get('size'), str) and type(item.get('quantity')) is int and item['quantity'] > 0 for item in expected):
        raise ValueError('Expected cart must be a list of items with id, size and positive integer quantity.')
    def normalize(items):
        return Counter((item.get('id'), item.get('size'), item.get('quantity')) for item in items)
    cart = record.get('final_cart')
    if not isinstance(cart, list):
        success, reason = None, 'Final cart was not captured.'
    else:
        success = all(isinstance(item, dict) for item in cart) and normalize(cart) == normalize(expected)
        reason = 'Cart exactly matches the expected items.' if success else 'Cart does not exactly match the expected items.'
    return {'success': success, 'reason': reason, 'expected_cart': expected, 'actual_cart': cart,
            'termination': record.get('termination'), 'error': record.get('error'),
            'browser_actions': record.get('browser_actions'), 'decisions': record.get('decisions'),
            'elapsed_seconds': record.get('elapsed_seconds'), 'trace_path': record.get('trace_path')}


def main() -> None:
    parser = argparse.ArgumentParser(description='Evaluate a saved Python agent trace.')
    parser.add_argument('trace', type=Path, nargs='?', help='Path to trace.json; defaults to the most recent Python trace')
    parser.add_argument('--product-id', default='blue-mug')
    parser.add_argument('--size', default='12 oz')
    parser.add_argument('--quantity', type=int, default=1)
    parser.add_argument('--task-file', type=Path, help='JSON task definition with expected_cart')
    args = parser.parse_args()
    task = json.loads(args.task_file.read_text()) if args.task_file else None
    if args.trace is None:
        runs_dir = PROJECT_ROOT / 'runs'
        candidates = []
        for path in runs_dir.glob('*/trace.json'):
            try:
                item = json.loads(path.read_text())
                if 'final_cart' in item and (task is None or item.get('goal') == task.get('goal')):
                    candidates.append((path.stat().st_mtime_ns, path))
            except (OSError, ValueError):
                continue
        if not candidates:
            parser.error('No matching Python trace found in runs/. Run the agent first or provide a trace path.')
        args.trace = max(candidates)[1]
    try:
        record = json.loads(args.trace.read_text())
    except (OSError, ValueError) as exc:
        parser.error(f'Cannot read trace {args.trace}: {exc}')
    if task and record.get('goal') != task.get('goal'):
        parser.error('Trace goal does not match the task file goal.')
    result = evaluate(record, product_id=args.product_id, size=args.size, quantity=args.quantity,
                      expected_cart=task['expected_cart'] if task is not None else None)
    output = args.trace.with_name('evaluation.json')
    output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + '\n')
    print(json.dumps(result, indent=2, ensure_ascii=False))
    print(f'Evaluation saved to {output.resolve()}')
    if result['success'] is not True:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
