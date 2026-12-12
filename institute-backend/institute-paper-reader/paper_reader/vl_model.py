"""Reading one block (a crop of the page) with PaddleOCR-VL-1.8, a 0.9 billion parameter vision-language model, run on our own machine.

The model answers a short instruction ("OCR:", "Formula Recognition:", "Table Recognition:") about one picture: text and formulas come
back as text and LaTeX. Settings are the ones tested in Phase 0: 16-bit numbers, at most 700 new tokens, no sampling (the same crop
always gives the same answer).
"""
import os

MODEL_NAME = "PaddlePaddle/PaddleOCR-VL-1.8"
MAX_NEW_TOKENS = 700
PROMPTS = {"table": "Table Recognition:", "display_formula": "Formula Recognition:"}
DEFAULT_PROMPT = "OCR:"
CROP_MARGIN_X, CROP_MARGIN_Y = 6, 4


class PaddleVL:
    def __init__(self, device: str = "cuda"):
        import torch                                      # imported here: only the worker image has the OCR libraries
        from transformers import AutoModelForImageTextToText, AutoProcessor
        self.torch, self.device = torch, device
        self.processor = AutoProcessor.from_pretrained(MODEL_NAME)
        dtype = getattr(torch, os.environ.get("PAPER_READER_DTYPE", "float16"))
        self.model = AutoModelForImageTextToText.from_pretrained(MODEL_NAME, dtype=dtype, device_map=device, use_kernels=False).eval()
        self.end_token = self.processor.tokenizer.eos_token_id

    def read(self, page_image, box: tuple, label: str) -> tuple[str, int]:
        """(text, number of tokens) of the part of the page inside `box`."""
        x0, y0, x1, y1 = box
        crop = page_image.crop((int(x0) - CROP_MARGIN_X, int(y0) - CROP_MARGIN_Y, int(x1) + CROP_MARGIN_X, int(y1) + CROP_MARGIN_Y))
        message = [{"role": "user", "content": [{"type": "image", "image": crop}, {"type": "text", "text": PROMPTS.get(label, DEFAULT_PROMPT)}]}]
        inputs = self.processor.apply_chat_template(message, add_generation_prompt=True, tokenize=True, return_dict=True,
                                                    return_tensors="pt").to(self.device)
        inputs.pop("token_type_ids", None)
        inputs["pixel_values"] = inputs["pixel_values"].to(self.model.dtype)
        with self.torch.inference_mode():
            ids = self.model.generate(**inputs, max_new_tokens=MAX_NEW_TOKENS, do_sample=False,
                                      eos_token_id=self.end_token, pad_token_id=self.end_token)
        new = ids[0][inputs["input_ids"].shape[1]:]
        return self.processor.decode(new, skip_special_tokens=True), len(new)
