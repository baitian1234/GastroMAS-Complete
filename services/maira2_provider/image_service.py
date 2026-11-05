"""Image backend lifecycle and study mapping. No GPU imports in mock mode."""
import json
import os
import threading
from pathlib import Path

class BackendError(Exception):
    def __init__(self, status, code, message):
        self.status, self.code, self.message = status, code, message

class ImageService:
    def __init__(self, engine_factory=None):
        self.mode = os.environ.get("M1_IMAGE_BACKEND", "mock")
        if self.mode not in {"mock", "maira"}:
            raise ValueError("M1_IMAGE_BACKEND must be mock or maira")
        self.engine_factory = engine_factory
        self.engine = None
        self.lock = threading.Lock()
        self.studies = {}
        self.version = "mock-v1"

    def start(self):
        if self.mode == "mock":
            return
        for name in ["M1_MODEL_DIR", "M1_IMAGE_DIR", "M1_STUDIES_FILE", "M1_MODEL_VERSION"]:
            if not os.environ.get(name):
                raise ValueError("Missing required configuration: " + name)
        model_dir = Path(os.environ["M1_MODEL_DIR"])
        image_dir = Path(os.environ["M1_IMAGE_DIR"])
        if not model_dir.is_dir() or not image_dir.is_dir():
            raise ValueError("Model or image directory does not exist")
        entries = json.loads(Path(os.environ["M1_STUDIES_FILE"]).read_text(encoding="utf-8"))
        if not isinstance(entries, list):
            raise ValueError("Study manifest must be a list")
        for entry in entries:
            required = {"case_id", "study_id", "frontal_image_id"}
            allowed = required | {"lateral_image_id", "indication", "technique", "comparison"}
            if not isinstance(entry, dict) or not required <= entry.keys() or entry.keys() - allowed:
                raise ValueError("Invalid study entry; reference reports are not allowed")
            if any(not isinstance(x, str) or not x.strip() for x in entry.values() if x is not None):
                raise ValueError("Study fields must be nonempty strings or null")
            if any(not isinstance(entry[k], str) or not entry[k].strip() for k in required):
                raise ValueError("Required study fields must be nonempty strings")
            key = (entry["case_id"], entry["study_id"])
            if key in self.studies:
                raise ValueError("Duplicate study entry")
            self.studies[key] = entry
        self.version = os.environ["M1_MODEL_VERSION"]
        if self.engine_factory is None:
            from maira_backend.engine import MairaEngine
            self.engine_factory = MairaEngine
        self.engine = self.engine_factory(model_dir, image_dir, os.environ.get("M1_DEVICE", "cuda:0"))
        try:
            self.engine.load()
        except Exception:
            self.close()
            raise

    def close(self):
        if self.engine is not None:
            self.engine.close()
            self.engine = None

    def readiness(self):
        return {"image_backend": self.mode,
                "ready": self.mode == "mock" or bool(self.engine and self.engine.ready),
                "busy": self.lock.locked(), "text_backend": "mock"}

    def infer(self, case_id, study_id):
        if self.mode == "mock":
            return {"findings_text": "这是模拟生成的影像所见。", "observations": [],
                    "source_asset_ids": [], "grounding": [], "grounding_coordinate_space": None,
                    "elapsed_seconds": None}
        entry = self.studies.get((case_id, study_id))
        if entry is None:
            raise BackendError(404, "STUDY_NOT_FOUND", "未找到该病例下的检查")
        if not self.engine or not self.engine.ready:
            raise BackendError(503, "MODEL_NOT_READY", "模型尚未就绪")
        if not self.lock.acquire(blocking=False):
            raise BackendError(429, "GPU_BUSY", "GPU 正忙，请稍后重试；当前没有任务队列")
        try:
            fields = ["frontal_image_id", "lateral_image_id", "indication", "technique", "comparison"]
            result = self.engine.generate(**{k:entry.get(k) for k in fields}, grounded=False)
            if not isinstance(result.get("findings"), str) or not result["findings"].strip():
                raise RuntimeError("Empty model findings")
            return {"findings_text": result["findings"], "observations": [],
                    "source_asset_ids": [entry[k] for k in fields[:2] if entry.get(k)],
                    "grounding": result.get("grounding", []),
                    "grounding_coordinate_space": result.get("grounding_coordinate_space"),
                    "elapsed_seconds": result.get("elapsed_seconds")}
        except FileNotFoundError:
            raise BackendError(404, "IMAGE_NOT_FOUND", "检查对应的影像文件不存在") from None
        except ValueError:
            raise BackendError(422, "INVALID_IMAGE", "影像输入不符合模型要求") from None
        finally:
            self.lock.release()
