"""GPU inference using the official MAIRA-2 model and processor."""
from pathlib import Path
import time
import os

from maira_backend.images import load_image


class MairaEngine:
    def __init__(self, model_dir: Path, image_dir: Path, device="cuda:0"):
        self.model_dir = Path(model_dir)
        self.image_dir = Path(image_dir)
        self.device = device
        self.ready = False

    def load(self):
        print("MODEL_STAGE: importing torch", flush=True)
        import torch
        print("MODEL_STAGE: importing Transformers model classes", flush=True)
        from transformers import AutoModelForCausalLM, AutoProcessor
        print("MODEL_STAGE: imports complete; checking CUDA and local weights", flush=True)

        if not self.device.startswith("cuda") or not torch.cuda.is_available():
            raise RuntimeError("A Slurm-allocated CUDA GPU is required for this runner")
        if not (self.model_dir / "model.safetensors.index.json").is_file():
            raise FileNotFoundError("The local MAIRA-2 model repository is missing")
        self.torch = torch
        dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
        self.dtype = dtype
        print("MODEL_STAGE: loading processor", flush=True)
        self.processor = AutoProcessor.from_pretrained(
            self.model_dir, trust_remote_code=True, local_files_only=True,
        )
        print("MODEL_STAGE: processor ready; loading weights then moving model to GPU", flush=True)
        self.model = AutoModelForCausalLM.from_pretrained(
            self.model_dir, torch_dtype=dtype, low_cpu_mem_usage=True,
            trust_remote_code=True, local_files_only=True,
        ).eval()
        # Recheck after slow imports/loading because memory availability can change.
        free_bytes, total_bytes = torch.cuda.mem_get_info(self.device)
        required = float(os.environ.get("M1_MIN_FREE_GIB", "24")) * 1024**3
        print(f"GPU_RECHECK: free={free_bytes / 1024**3:.2f} GiB required={required / 1024**3:.2f} GiB", flush=True)
        if free_bytes < required:
            raise RuntimeError("GPU free memory fell below threshold; refusing model transfer")
        self.model = self.model.to(self.device)
        self.ready = True
        print("MODEL_STAGE: model ready", flush=True)

    def generate(self, frontal_image_id, lateral_image_id=None, indication=None,
                 technique=None, comparison=None, grounded=False):
        if not self.ready:
            raise RuntimeError("Model is not ready")
        frontal = load_image(self.image_dir, frontal_image_id)
        lateral = load_image(self.image_dir, lateral_image_id) if lateral_image_id else None
        started = time.monotonic()
        inputs = self.processor.format_and_preprocess_reporting_input(
            current_frontal=frontal, current_lateral=lateral, prior_frontal=None,
            indication=indication, technique=technique, comparison=comparison,
            prior_report=None, get_grounding=grounded, return_tensors="pt",
        ).to(device=self.device, dtype=self.dtype)
        with self.torch.inference_mode():
            outputs = self.model.generate(
                **inputs, max_new_tokens=450 if grounded else 300,
                do_sample=False, use_cache=True,
            )
        prompt_length = inputs["input_ids"].shape[-1]
        raw_text = self.processor.decode(outputs[0][prompt_length:], skip_special_tokens=True).strip()
        parsed = self.processor.convert_output_to_plaintext_or_grounded_sequence(raw_text)
        grounding = []
        if isinstance(parsed, str):
            findings = parsed
        else:
            findings = " ".join(sentence for sentence, _ in parsed)
            for sentence, boxes in parsed:
                grounding.append({
                    "sentence": sentence,
                    "boxes": [list(self.processor.adjust_box_for_original_image_size(box, *frontal.size))
                              for box in (boxes or [])],
                })
        return {
            "model": "microsoft/maira-2", "findings": findings, "grounding": grounding,
            "grounding_coordinate_space": "original_frontal_image_normalized_xyxy",
            "elapsed_seconds": round(time.monotonic() - started, 3),
        }

    def close(self):
        self.ready = False
        if hasattr(self, "model"):
            del self.model
            self.torch.cuda.empty_cache()
