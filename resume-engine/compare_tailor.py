"""Explicit local provider comparison. Only the bundled synthetic resume is sent.

Requires the existing gateway, authorized free projects, actual quota Redis and
a user ID for accounting. Never use a production resume or reset counters.
"""
import argparse
import json
from pathlib import Path
from unittest.mock import patch

from explain_tailor import diagnose, g, import_text
from app.services.ai_gateway import gateway, registry


def comparison_settings(cfg, names):
    """Restrict routes to one already-authorized model, retaining all limits."""
    if not cfg or not cfg.enabled or not cfg.keys or any(k.project == "shared" for k in cfg.keys):
        raise ValueError("A configured gateway with confirmed project mappings is required.")
    models = {m.model_id: m for m in registry.routes(cfg, "resume_tailor", True, 0, 1)}
    if any(name not in models for name in names):
        raise ValueError("Each requested free model must already be authorized for resume_tailor.")
    for name in names:
        model = models[name].model_copy(update={"thinking_level": registry.LEVELS[name][0]})
        yield cfg.model_copy(update={"models": (model,), "fallback": False, "attempts": 1})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--owner", required=True, help="Existing gateway quota owner")
    parser.add_argument("--confirm-free", action="store_true", required=True,
                        help="Confirm billing is disabled and free access and quota are verified")
    parser.add_argument("--compare", action="store_true", help="Also try gemini-helium once")
    args = parser.parse_args()
    names = [registry.PRIMARY] + (["gemini-helium"] if args.compare else [])
    try:
        configs = list(comparison_settings(registry.settings(), names))
    except ValueError as exc:
        parser.error(str(exc))
    case = json.loads((Path(__file__).parent / "tests/tailor_replay.json").read_text())["java"]
    _, _, data = g.prepare(import_text(case["resume"]), case["job"])
    for cfg in configs:
        name = cfg.models[0].model_id
        # Use the real gateway lock, project/user reservations and provider.
        results = []

        def dispatch(**kwargs):
            result = gateway.generate(**kwargs)
            results.append(result)
            return result

        with patch.object(gateway, "settings", return_value=cfg), \
                patch.object(g.ai_gateway, "generate", dispatch):
            try:
                proposal = g.generate(data, redis=None, owner=args.owner, dispatch=None)
            except gateway.GatewayError as exc:
                raise SystemExit(f"{name} blocked or failed (HTTP {exc.status_code}).") from None
        result, = results
        pdf = Path(f"synthetic-{name}.pdf")
        report = diagnose(case, proposal, pdf_path=pdf)
        report["provider"] = {key: getattr(result, key) for key in (
            "model_used", "attempts", "latency_ms", "input_tokens", "output_tokens", "thinking_tokens")}
        report["pdf"] = str(pdf)
        print(json.dumps(report, indent=2, default=lambda s: sorted(s, key=str)))


if __name__ == "__main__":
    main()
