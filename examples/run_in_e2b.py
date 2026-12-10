"""Run deterministic kernel checks inside an isolated E2B cloud sandbox."""

from __future__ import annotations

try:
    from e2b import Sandbox
except ImportError:
    Sandbox = None  # type: ignore[assignment]

SNIPPET = (
    "from agent_assurance_kernel import evaluate_dmn_table, verify_double_entry_ledger; "
    "d = evaluate_dmn_table({'id': 'gate', 'hit_policy': 'UNIQUE', 'rules': "
    "[{'id': 'ok', 'when': {'residual': 0}, 'then': {'allow': True}}]}, {'residual': 0}); "
    "l = verify_double_entry_ledger([{'id': 'j1', 'lines': ["
    "{'account': 'escrow', 'debit_cents': 50000}, {'account': 'payout', 'credit_cents': 50000}]}]); "
    "print({'dmn_ok': d['ok'], 'allow': d['result']['allow'], 'ledger_ok': l['ok']})"
)


def main() -> None:
    if Sandbox is None:
        print("Optional dependency `e2b` missing; install via `pip install agent-assurance-kernel[e2b]`.")
        return
    with Sandbox.create() as sandbox:
        sandbox.commands.run("python3 -m pip install -q agent-assurance-kernel")
        print(sandbox.commands.run(f'python3 -c "{SNIPPET}"').stdout.strip())


if __name__ == "__main__":
    main()
