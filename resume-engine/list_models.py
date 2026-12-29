"""Show local routing configuration without sending a provider request."""
from app.services.ai_gateway import settings

if __name__ == "__main__":
    config = settings()
    if config and config.enabled:
        for model in sorted(config.models, key=lambda m: m.priority):
            print(model.model_id, "configured" if model.enabled else "disabled")
    else:
        print("Remote generation disabled or configuration unavailable.")
