from django.apps import AppConfig
import os


class ApiConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "api"

    def ready(self):
        if os.environ.get("RUN_MAIN") != "true" and not os.environ.get(
            "GUNICORN_WORKER"
        ):
            return

        try:
            from api.utils.graph_cache import preload_region

            print("[Startup] Preloading graph for default region: greater_manchester")
            preload_region("greater_manchester")
            print("[Startup] Graph precomputation complete.")
        except Exception as e:
            print(f"[Startup] Graph precomputation skipped: {e}")

        import threading

        def _warmup_semantic():
            try:
                from api.utils.category_embeddings import warmup

                warmup()
            except Exception:
                pass

        threading.Thread(target=_warmup_semantic, daemon=True).start()
