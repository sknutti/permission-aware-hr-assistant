# ty vs pyright probes

Deliberately wrong code from the ty/pyright LearnHarness session (ty 0.0.105, Nov 2026).
Excluded from ruff and from the default ty and pyright runs. Rerun after a ty upgrade
and compare with the notes below.

```
uv run ty check tools/typrobe/<file>.py
uv run pyright tools/typrobe/<file>.py
```

- `empty.py`: pyright strict reports an empty literal (`x = []`, `{}`) at its first use, not where it's assigned.
- `narrow.py`: narrowing `NotRequired` TypedDict keys with `.get`, `in` and `match`. `via_in_negative` is wrong on purpose; ty 0.0.105 missed it.
- `supp.py`: which suppression comment each checker honours, and which ones are stale.
